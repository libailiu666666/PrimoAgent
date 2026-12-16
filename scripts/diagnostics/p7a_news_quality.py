"""P7A supplementary: article-level ID, summary/body text availability, form splits."""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from src.config.paths import ALPHA_VANTAGE_DATA_DIR, FINNHUB_DATA_DIR, NEWS_DATA_DIR


def main():
    out = {}

    # Finnhub: article ID uniqueness + summary availability
    fh_ids = []
    fh_summary_lens = []
    fh_n = 0
    fh_summary_nonempty = 0
    for p in sorted(FINNHUB_DATA_DIR.glob("*_news.parquet")):
        df = pd.read_parquet(p)
        fh_n += len(df)
        if "id" in df.columns:
            fh_ids.extend(df["id"].astype(str).tolist())
        if "summary" in df.columns:
            s = df["summary"].fillna("").astype(str)
            fh_summary_nonempty += int((s.str.strip() != "").sum())
            fh_summary_lens.extend(s.str.len().tolist())
    out["finnhub"] = {
        "n_rows": fh_n,
        "id_count": len(fh_ids),
        "id_unique": len(set(fh_ids)),
        "summary_nonempty": fh_summary_nonempty,
        "summary_avg_len": round(float(pd.Series(fh_summary_lens).mean()), 1) if fh_summary_lens else None,
        "summary_p50_len": round(float(pd.Series(fh_summary_lens).median()), 1) if fh_summary_lens else None,
    }

    # Alpha Vantage: summary/body availability + authors
    av_n = 0
    av_summary_nonempty = 0
    av_authors_nonempty = 0
    av_summary_lens = []
    for p in sorted((ALPHA_VANTAGE_DATA_DIR / "news").glob("*_news.parquet")):
        df = pd.read_parquet(p)
        av_n += len(df)
        if "summary" in df.columns:
            s = df["summary"].fillna("").astype(str)
            av_summary_nonempty += int((s.str.strip() != "").sum())
            av_summary_lens.extend(s.str.len().tolist())
        if "authors" in df.columns:
            av_authors_nonempty += int(df["authors"].fillna("").astype(str).str.strip().ne("").sum())
    out["alpha_vantage"] = {
        "n_rows": av_n,
        "summary_nonempty": av_summary_nonempty,
        "authors_nonempty": av_authors_nonempty,
        "summary_avg_len": round(float(pd.Series(av_summary_lens).mean()), 1) if av_summary_lens else None,
        "summary_p50_len": round(float(pd.Series(av_summary_lens).median()), 1) if av_summary_lens else None,
    }

    # Unified SEC: form split + title/summary availability
    prim = pd.read_parquet(NEWS_DATA_DIR / "news_events_primary.parquet")
    sec = prim[prim["provider"] == "sec"]
    out["sec_unified"] = {
        "n_rows": int(len(sec)),
        "form_counts": {str(k): int(v) for k, v in sec["form_type"].value_counts().items()},
        "summary_nonempty": int((sec["summary"].fillna("").astype(str).str.strip() != "").sum()),
        "url_nonempty": int((sec["url"].fillna("").astype(str).str.strip() != "").sum()),
    }

    # Finnhub in unified: summary availability + per-source-quality tier
    fh = prim[prim["provider"] == "finnhub"]
    out["finnhub_unified"] = {
        "n_rows": int(len(fh)),
        "summary_nonempty": int((fh["summary"].fillna("").astype(str).str.strip() != "").sum()),
        "by_quality": {str(k): int(v) for k, v in fh["source_quality"].value_counts(dropna=False).items()},
    }

    # Finnhub unified date window
    fh_pub = pd.to_datetime(fh["published_at"], utc=True)
    out["finnhub_unified"]["pub_min"] = fh_pub.min().isoformat()
    out["finnhub_unified"]["pub_max"] = fh_pub.max().isoformat()

    print(json.dumps(out, indent=2, ensure_ascii=False))
    dest = Path("output/diagnostics/p7a_news_quality.json")
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
