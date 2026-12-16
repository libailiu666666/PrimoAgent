"""P7A read-only news data audit.

Audits the ACTUAL raw news/filing artifacts (Finnhub, Alpha Vantage, SEC
EDGAR, transcripts) and the unified news_events tables, computing per-source
scale, PIT field integrity, dedup, article-ID/company-mapping coverage, and
per-stock/per-year/per-trading-day coverage for Track A (30) vs Track B (8).

Read-only: never writes to frozen data. Results go to a new diagnostics dir.
"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from src.config.paths import (
    ALPHA_VANTAGE_DATA_DIR,
    DATA_DIR,
    FINNHUB_DATA_DIR,
    NEWS_DATA_DIR,
    SEC_DATA_DIR,
    TIINGO_CACHE_DIR,
)

TRACK_A_30 = [
    "AAPL", "AMD", "AMZN", "AVGO", "BA", "BAC", "CAT", "COST", "CVX",
    "GOOGL", "GS", "HD", "JNJ", "JPM", "KO", "LLY", "MCD", "META", "MSFT",
    "NEE", "NFLX", "NVDA", "ORCL", "PFE", "PG", "TSLA", "UNH", "V", "WMT", "XOM",
]
TRACK_B_8 = ["AAPL", "AMZN", "BA", "JNJ", "META", "NFLX", "TSLA", "WMT"]

OUT = Path("output/diagnostics/p7a_news_audit.json")


def _tz(v):
    if v is None:
        return None
    try:
        return pd.Timestamp(v).tzinfo is not None
    except Exception:
        return None


def _iso(v):
    try:
        return pd.Timestamp(v).isoformat()
    except Exception:
        return str(v)


def audit_raw_provider_sources():
    """Per-source raw file counts + per-symbol rows + date range."""
    report = {}

    # Finnhub (30 symbols)
    fh = {}
    for p in sorted(FINNHUB_DATA_DIR.glob("*_news.parquet")):
        sym = p.stem.replace("_news", "")
        df = pd.read_parquet(p)
        pub = pd.to_datetime(df["published_at"], utc=True, errors="coerce")
        fh[sym] = {
            "rows": int(len(df)),
            "cols": list(df.columns),
            "pub_min": _iso(pub.min()) if len(df) else None,
            "pub_max": _iso(pub.max()) if len(df) else None,
        }
    report["finnhub"] = {
        "n_symbols": len(fh),
        "symbols": sorted(fh.keys()),
        "total_rows": sum(v["rows"] for v in fh.values()),
        "per_symbol": fh,
    }

    # Alpha Vantage news (8 symbols)
    av = {}
    for p in sorted((ALPHA_VANTAGE_DATA_DIR / "news").glob("*_news.parquet")):
        sym = p.stem.replace("_news", "")
        df = pd.read_parquet(p)
        pub = pd.to_datetime(df["published_at"], utc=True, errors="coerce")
        av[sym] = {
            "rows": int(len(df)),
            "cols": list(df.columns),
            "pub_min": _iso(pub.min()) if len(df) else None,
            "pub_max": _iso(pub.max()) if len(df) else None,
        }
    report["alpha_vantage"] = {
        "n_symbols": len(av),
        "symbols": sorted(av.keys()),
        "total_rows": sum(v["rows"] for v in av.values()),
        "per_symbol": av,
    }

    # SEC submissions (30 symbols) — raw form counts
    sec = {}
    for p in sorted(SEC_DATA_DIR.glob("*_submissions.parquet")):
        sym = p.stem.replace("_submissions", "")
        df = pd.read_parquet(p)
        vc = df["form"].value_counts().to_dict() if "form" in df.columns else {}
        acc = pd.to_datetime(df.get("acceptance_datetime"), utc=True, errors="coerce")
        sec[sym] = {
            "rows": int(len(df)),
            "form_counts": {str(k): int(v) for k, v in vc.items()},
            "acc_min": _iso(acc.min()) if len(df) else None,
            "acc_max": _iso(acc.max()) if len(df) else None,
        }
    report["sec_submissions"] = {
        "n_symbols": len(sec),
        "symbols": sorted(sec.keys()),
        "total_rows": sum(v["rows"] for v in sec.values()),
        "per_symbol": sec,
    }

    # Transcripts
    tp = ALPHA_VANTAGE_DATA_DIR / "transcripts" / "transcript_segments.parquet"
    if tp.exists():
        tdf = pd.read_parquet(tp)
        report["transcripts"] = {
            "rows": int(len(tdf)),
            "cols": list(tdf.columns),
            "symbols": sorted(tdf["symbol"].astype(str).unique().tolist()) if "symbol" in tdf.columns else None,
            "quarters": sorted(tdf["quarter"].astype(str).unique().tolist()) if "quarter" in tdf.columns else None,
        }
    else:
        report["transcripts"] = {"exists": False}

    return report


def audit_unified_tables():
    report = {}
    for name in ("news_events", "news_events_primary"):
        p = NEWS_DATA_DIR / f"{name}.parquet"
        if not p.exists():
            report[name] = {"exists": False}
            continue
        df = pd.read_parquet(p)
        prov = df["provider"].value_counts().to_dict() if "provider" in df.columns else {}
        sq = df["source_quality"].value_counts(dropna=False).to_dict() if "source_quality" in df.columns else {}
        et = df["event_type"].value_counts().to_dict() if "event_type" in df.columns else {}
        ek = df["event_kind"].value_counts().to_dict() if "event_kind" in df.columns else {}
        n_id = int(df["id"].nunique()) if "id" in df.columns else None
        n_id_null = int(df["id"].isna().sum()) if "id" in df.columns else None
        n_ticker = int(df["ticker"].nunique()) if "ticker" in df.columns else None
        n_url_empty = int(df["url"].isna().sum() + (df["url"] == "").sum()) if "url" in df.columns else None
        n_source_empty = int((df["source"].fillna("") == "").sum()) if "source" in df.columns else None
        pub = pd.to_datetime(df["published_at"], utc=True, errors="coerce")
        avl = pd.to_datetime(df["available_at"], utc=True, errors="coerce")
        ret = pd.to_datetime(df["retrieved_at"], utc=True, errors="coerce")
        pub_tz_ok = pub.dt.tz is not None
        avl_tz_ok = avl.dt.tz is not None
        ret_tz_ok = ret.dt.tz is not None
        report[name] = {
            "rows": int(len(df)),
            "cols": list(df.columns),
            "unique_ids": n_id,
            "id_null": n_id_null,
            "unique_tickers": n_ticker,
            "tickers": sorted(df["ticker"].astype(str).unique().tolist()) if "ticker" in df.columns else None,
            "provider_counts": {str(k): int(v) for k, v in prov.items()},
            "source_quality_counts": {str(k): int(v) for k, v in sq.items()},
            "event_type_counts": {str(k): int(v) for k, v in et.items()},
            "event_kind_counts": {str(k): int(v) for k, v in ek.items()},
            "url_empty": n_url_empty,
            "source_empty": n_source_empty,
            "published_min": _iso(pub.min()),
            "published_max": _iso(pub.max()),
            "available_min": _iso(avl.min()),
            "available_max": _iso(avl.max()),
            "retrieved_min": _iso(ret.min()),
            "retrieved_max": _iso(ret.max()),
            "published_tz_aware_all": bool(pub_tz_ok),
            "available_tz_aware_all": bool(avl_tz_ok),
            "retrieved_tz_aware_all": bool(ret_tz_ok),
        }
    return report


def audit_coverage():
    """Per-ticker/per-year coverage on the primary (dedup) table."""
    p = NEWS_DATA_DIR / "news_events_primary.parquet"
    df = pd.read_parquet(p)
    df = df.copy()
    df["year"] = pd.to_datetime(df["published_at"], utc=True).dt.year
    df["date"] = pd.to_datetime(df["available_at"], utc=True).dt.normalize()

    by_ticker_year = (
        df.groupby(["ticker", "year"]).size().reset_index(name="n")
    )
    ticker_year = {}
    for _, row in by_ticker_year.iterrows():
        ticker_year.setdefault(str(row["ticker"]), {})[int(row["year"])] = int(row["n"])

    # trading calendar from Tiingo OHLCV cache (union of 30 symbols)
    trading_days = None
    for sym in TRACK_A_30:
        p = TIINGO_CACHE_DIR / f"{sym}_ohlcv.parquet"
        if p.exists():
            d = pd.read_parquet(p)
            col = "date" if "date" in d.columns else d.index.name
            if col == "date":
                dates = pd.to_datetime(d["date"], utc=True).dt.normalize()
            else:
                dates = pd.to_datetime(d.index, utc=True).dt.normalize()
            if trading_days is None:
                trading_days = set(dates)
            else:
                trading_days |= set(dates)
    trading_days = sorted(trading_days or [])

    # per-trading-day: how many of Track B 8 symbols have >=1 primary news event available on that day
    per_day = {}
    for t in trading_days:
        mask = df["date"] == t
        if not mask.any():
            per_day[t.isoformat()] = {"n_track_b8": 0, "n_track_a30": 0}
            continue
        syms = set(df.loc[mask, "ticker"])
        n_b8 = len(syms & set(TRACK_B_8))
        n_a30 = len(syms & set(TRACK_A_30))
        per_day[t.isoformat()] = {"n_track_b8": n_b8, "n_track_a30": n_a30}

    # continuous common coverage window: days where ALL 8 track-B symbols have >=1 event
    all8_days = [t for t in trading_days if per_day.get(t.isoformat(), {}).get("n_track_b8", 0) == 8]

    return {
        "n_trading_days": len(trading_days),
        "trading_days_min": _iso(min(trading_days)) if trading_days else None,
        "trading_days_max": _iso(max(trading_days)) if trading_days else None,
        "by_ticker_year": ticker_year,
        "track_b8_all8_symbols_days": len(all8_days),
        "track_b8_all8_days_sample": [t.isoformat() for t in all8_days[:20]],
        "days_with_any_news_track_b8": sum(
            1 for t in trading_days if per_day.get(t.isoformat(), {}).get("n_track_b8", 0) > 0
        ),
    }


def main():
    report = {
        "track_a_30": TRACK_A_30,
        "track_b_8": TRACK_B_8,
        "raw_provider_sources": audit_raw_provider_sources(),
        "unified_tables": audit_unified_tables(),
        "coverage": audit_coverage(),
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(report, indent=2, ensure_ascii=False))
    print(f"\n[written] {OUT}")


if __name__ == "__main__":
    main()
