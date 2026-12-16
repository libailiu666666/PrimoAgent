"""Deduplication layer v1: exact URL + normalized-title match within a time
window (72h).

Syndicated copies of the same article share a headline and appear within
hours; recurring columns that reuse the same headline monthly must NOT be
merged, hence the time-window condition. Keeps the earliest/highest-quality
record as primary and records source_count (cross-source coverage becomes a
significance feature later). Fuzzy (rapidfuzz) and embedding layers are v2.
"""
from __future__ import annotations

import hashlib

import pandas as pd

from .schema import normalize_title

MAX_GAP = pd.Timedelta(hours=72)  # same event iff published within 72h


def _cluster_by_time(sub: pd.DataFrame) -> pd.Series:
    """Split a title-group into event clusters: consecutive rows more than
    MAX_GAP apart start a new cluster. Returns a cluster-index Series."""
    order = sub.sort_values("published_at")
    gaps = order["published_at"].diff()
    new_cluster = (gaps > MAX_GAP) | (gaps.isna())
    return new_cluster.cumsum().reindex(sub.index)


def dedup(events: pd.DataFrame) -> pd.DataFrame:
    events = events.copy()
    events["duplicate_group_id"] = ""

    def base_key(row) -> str:
        url = str(row["url"] or "").strip()
        if row["provider"] == "sec":
            # filings are unique by document; never title-merge amendments
            return "u:" + hashlib.sha1(url.encode()).hexdigest()[:16] if url else ""
        # syndicated copies of one article share (nearly) the same headline
        # but different proxy URLs, so the title is the identity for news
        nt = normalize_title(row["title"])
        if nt:
            return "t:" + hashlib.sha1(f"{row['ticker']}|{nt}".encode()).hexdigest()[:16]
        if url:
            return "u:" + hashlib.sha1(url.encode()).hexdigest()[:16]
        return ""  # ungroupable

    events["_base_key"] = events.apply(base_key, axis=1)
    ungrouped = events["_base_key"] == ""
    events.loc[ungrouped, "is_primary"] = True
    events.loc[ungrouped, "source_count"] = 1

    for gid, idx in events[~ungrouped].groupby("_base_key").groups.items():
        sub = events.loc[idx]
        if len(sub) == 1:
            events.loc[idx, "duplicate_group_id"] = gid
            events.loc[idx, "is_primary"] = True
            events.loc[idx, "source_count"] = 1
            continue
        # split into time-adjacent clusters; cluster k gets suffix k
        clusters = _cluster_by_time(sub)
        for c, cidx in clusters.groupby(clusters).groups.items():
            full_gid = gid if c == 1 else f"{gid}:{c}"
            csub = events.loc[cidx]
            order = csub.sort_values(["published_at", "source_quality", "id"],
                                     ascending=[True, False, True])
            primary_id = order.index[0]
            events.loc[cidx, "duplicate_group_id"] = full_gid
            events.loc[primary_id, "is_primary"] = True
            events.loc[cidx.drop(primary_id), "is_primary"] = False
            events.loc[cidx, "source_count"] = len(csub)
    events.drop(columns=["_base_key"], inplace=True)
    return events
