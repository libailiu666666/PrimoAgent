"""Normalize Alpha Vantage news into the unified news-events schema.

The provider-specific sentiment fields remain available in the source
parquets under ``output/data/alpha_vantage/news``.  This normalizer exposes
the common event fields used by the PIT-safe news query layer.
"""
from __future__ import annotations

import pandas as pd

from ..config.paths import ALPHA_VANTAGE_DATA_DIR
from .schema import (classify_event, empty_events_df, make_id, raw_hash,
                     source_quality)


def normalize_alpha_vantage() -> pd.DataFrame:
    frames: list[dict] = []
    news_dir = ALPHA_VANTAGE_DATA_DIR / "news"

    for path in sorted(news_dir.glob("*_news.parquet")):
        data = pd.read_parquet(path)
        for _, row in data.iterrows():
            published = pd.to_datetime(row.get("published_at"), utc=True, errors="coerce")
            retrieved = pd.to_datetime(row.get("retrieved_at"), utc=True, errors="coerce")
            if pd.isna(published):
                continue

            symbol = str(row.get("symbol") or path.stem.replace("_news", "")).upper()
            title = str(row.get("title") or "")
            url = str(row.get("url") or "")
            source = str(row.get("source") or "")
            digest = raw_hash("alpha_vantage", title, published, url)
            frames.append({
                "id": make_id(digest),
                "ticker": symbol,
                "provider": "alpha_vantage",
                "event_kind": "news",
                "form_type": "",
                "title": title,
                "summary": str(row.get("summary") or ""),
                "source": source,
                "url": url,
                "published_at": published,
                "available_at": published,
                "retrieved_at": retrieved,
                "source_quality": source_quality(source),
                "event_type": classify_event(title),
                "raw_hash": digest,
                "duplicate_group_id": "",
                "is_primary": pd.NA,
                "source_count": 1,
            })

    return pd.DataFrame(frames) if frames else empty_events_df()
