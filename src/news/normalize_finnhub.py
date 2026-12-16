"""Normalize Finnhub news parquets into the unified news_events schema."""
from __future__ import annotations

import pandas as pd

from ..config.paths import FINNHUB_DATA_DIR
from .schema import (classify_event, empty_events_df, make_id, raw_hash,
                     source_quality)

FINNHUB_DIR = FINNHUB_DATA_DIR


def normalize_finnhub(retrieved_at: pd.Timestamp) -> pd.DataFrame:
    out = empty_events_df()
    frames = []
    for p in sorted(FINNHUB_DIR.glob("*_news.parquet")):
        df = pd.read_parquet(p)
        for _, r in df.iterrows():
            pub = pd.Timestamp(r["published_at"])
            if pub.tzinfo is None:
                pub = pub.tz_localize("UTC")
            else:
                pub = pub.tz_convert("UTC")
            h = raw_hash("finnhub", str(r["headline"]), pub, str(r["url"]))
            frames.append({
                "id": make_id(h),
                "ticker": str(r["symbol"]).upper(),
                "provider": "finnhub",
                "event_kind": "news",
                "form_type": "",
                "title": r["headline"],
                "summary": r.get("summary") or "",
                "source": r.get("source") or "",
                "url": r.get("url") or "",
                "published_at": pub,
                "available_at": pub,   # = published_at until retrieval delay is proven
                "retrieved_at": retrieved_at,
                "source_quality": source_quality(r.get("source")),
                "event_type": classify_event(r["headline"]),
                "raw_hash": h,
                "duplicate_group_id": "",
                "is_primary": pd.NA,
                "source_count": 1,
            })
    if frames:
        out = pd.DataFrame(frames)
    return out
