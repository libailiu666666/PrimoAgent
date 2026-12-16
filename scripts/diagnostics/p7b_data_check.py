"""P7B read-only data check: transcripts / alpha_vantage / evidence subset text."""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from src.config.paths import ALPHA_VANTAGE_DATA_DIR, NEWS_DATA_DIR


def main():
    out = {}

    # Transcripts
    tp = ALPHA_VANTAGE_DATA_DIR / "transcripts" / "transcript_segments.parquet"
    tdf = pd.read_parquet(tp)
    t_content = tdf["content"].fillna("").astype(str)
    out["transcripts"] = {
        "rows": int(len(tdf)),
        "cols": list(tdf.columns),
        "content_nonempty": int((t_content.str.strip() != "").sum()),
        "content_avg_len": round(float(t_content.str.len().mean()), 1),
        "content_p50_len": round(float(t_content.str.len().median()), 1),
        "has_published_at": "published_at" in tdf.columns,
        "quarters": sorted(tdf["quarter"].astype(str).unique().tolist()),
        "speakers_top": {str(k): int(v) for k, v in tdf["speaker"].value_counts().head(6).items()},
        "sample": tdf[["symbol", "quarter", "speaker", "title"]].head(3).to_dict("records"),
    }

    # Alpha Vantage news: independent read + stable id feasibility
    av_frames = []
    for p in sorted((ALPHA_VANTAGE_DATA_DIR / "news").glob("*_news.parquet")):
        d = pd.read_parquet(p)
        av_frames.append(d)
    av = pd.concat(av_frames, ignore_index=True)
    av_summary = av["summary"].fillna("").astype(str)
    out["alpha_vantage"] = {
        "rows": int(len(av)),
        "cols": list(av.columns),
        "summary_nonempty": int((av_summary.str.strip() != "").sum()),
        "url_nonempty": int(av["url"].fillna("").astype(str).str.strip().ne("").sum()),
        "has_id_col": "id" in av.columns,
        "has_authors": "authors" in av.columns,
        "published_range": [str(av["published_at"].min()), str(av["published_at"].max())],
        "sample_title": av["title"].head(2).tolist(),
    }

    # evidence subset (limited): has_body + event_type distribution
    ev = pd.read_parquet(Path("output/news_evidence/v1/limited/evidence.parquet"))
    ev_has_body = ev[ev["has_body"]]
    out["evidence_limited"] = {
        "rows": int(len(ev)),
        "has_body": int(ev["has_body"].sum()),
        "by_provider": {str(k): int(v) for k, v in ev["provider"].value_counts().items()},
        "finnhub_has_body_event_types": {
            str(k): int(v) for k, v in
            ev_has_body[ev_has_body["provider"] == "finnhub"]["event_type"].value_counts().items()
        },
        "finnhub_summary_len_p50": round(
            float(ev_has_body[ev_has_body["provider"] == "finnhub"]["summary"].str.len().median()), 1
        ),
    }

    print(json.dumps(out, indent=2, ensure_ascii=False))
    dest = Path("output/diagnostics/p7b_data_check.json")
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
