"""Unified news-event schema for FinSentinel.

Every news/filing item from any provider is normalized into one table
(news_events) with strict point-in-time timestamps:

- published_at: when the event became public (provider-reported, UTC)
- available_at: when FinSentinel may look at it (>= published_at; equals
  published_at until a source proves a real retrieval delay)
- retrieved_at: when WE fetched it (provenance/audit only, never used for
  historical decisions)

All timestamps are tz-aware UTC.
"""
from __future__ import annotations

import hashlib
import re
from datetime import timezone

import pandas as pd

UTC = timezone.utc

NEWS_COLUMNS = [
    "id",                 # stable short hash
    "ticker",
    "provider",           # finnhub | sec | gdelt | ...
    "event_kind",         # news | filing
    "form_type",          # SEC only: 8-K / 10-K / 10-Q
    "title",
    "summary",
    "source",
    "url",
    "published_at",       # UTC
    "available_at",       # UTC, >= published_at
    "retrieved_at",       # UTC, audit only
    "source_quality",     # 3=Tier A, 2=Tier B, 1=Tier C
    "event_type",         # rule-based classification (v1)
    "raw_hash",
    "duplicate_group_id",
    "is_primary",
    "source_count",       # how many sources reported the same event
]


def empty_events_df() -> pd.DataFrame:
    df = pd.DataFrame({c: pd.Series(dtype="object") for c in NEWS_COLUMNS})
    for c in ("published_at", "available_at", "retrieved_at"):
        df[c] = pd.Series(dtype="datetime64[ns, UTC]")
    for c in ("source_quality", "source_count"):
        df[c] = pd.Series(dtype="Int64")
    df["is_primary"] = pd.Series(dtype="boolean")
    return df


def raw_hash(provider: str, title: str, published_at, url: str) -> str:
    payload = f"{provider}|{title}|{published_at}|{url}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def make_id(h: str) -> str:
    return h[:16]


# --- source quality tiers (rule-based, fixed BEFORE any experiment) ---
_TIER_A = ("reuters", "associated press", "ap ", "ap,", "sec edgar")
_TIER_B = ("cnbc", "wall street journal", "wsj", "bloomberg", "marketwatch",
           "barron", "financial times", "benzinga", "investing.com")


def source_quality(source: str) -> int:
    s = (source or "").lower()
    if any(t in s for t in _TIER_A):
        return 3
    if any(t in s for t in _TIER_B):
        return 2
    return 1


# --- event classification v1: keyword rules ---
_RULES = [
    ("earnings", ("earnings", "quarterly result", "quarterly profit", "revenue",
                  "eps ", "beats estimates", "misses estimates", "profit rose",
                  "profit fell", "net income")),
    ("guidance", ("guidance", "outlook", "forecast", "raises view", "cuts view")),
    ("merger_acquisition", ("merger", "acquisition", "acquire", "takeover",
                            "buyout", "to buy ", "acquires")),
    ("management_change", ("ceo", "cfo", "resign", "steps down", "stepped down",
                           "appoint", "named chief", "executive chairman")),
    ("analyst_rating", ("upgrade", "downgrade", "price target", "initiates coverage",
                        "rated new", "rating")),
    ("dividend_capital_return", ("dividend", "buyback", "share repurchase",
                                 "stock split", "special payout")),
    ("financing", ("offering", "bond ", "notes offering", "convertible",
                   "credit facility", "ipo")),
    ("lawsuit_regulation", ("lawsuit", "sues", "sued", "antitrust", "probe",
                            "charges", "fine", "regulator", "subpoena")),
    ("product", ("launch", "unveil", "introduces", "announces new")),
    ("cybersecurity", ("hack", "breach", "cyber", "ransomware", "data leak")),
    ("macro", ("fed ", "federal reserve", "inflation", "cpi", "rate hike",
               "interest rate", "jobs report", "tariff", "gdp")),
]


def classify_event(title: str, form_type: str = "") -> str:
    if form_type:
        return {
            "8-K": "corporate_event",
            "10-K": "annual_report",
            "10-Q": "quarterly_report",
        }.get(form_type.upper(), "filing")
    t = (title or "").lower()
    for label, kws in _RULES:
        if any(k in t for k in kws):
            return label
    return "other"


def normalize_title(title: str) -> str:
    """Lowercase, strip punctuation/source suffixes, collapse whitespace.

    Used for exact-match dedup layer v1 (URL layer is separate)."""
    t = (title or "").lower()
    t = re.sub(r"\s*(-|–|—|\||:)\s*(reuters|bloomberg|cnbc|ap|associated press|"
               r"wall street journal|wsj|marketwatch|barron.?s|yahoo finance|"
               r"benzinga|investing\.com)\s*$", "", t)
    t = re.sub(r"[^a-z0-9 ]+", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t


def query_events(events: pd.DataFrame, ticker: str, signal_time: pd.Timestamp,
                 lookback_start: pd.Timestamp | None = None) -> pd.DataFrame:
    """The ONLY way the News Agent may read news: strict PIT filter.

    Returns events with available_at <= signal_time (and, if given,
    available_at > lookback_start), sorted by available_at.
    """
    if signal_time.tzinfo is None:
        raise ValueError("signal_time must be tz-aware (UTC)")
    m = (events["ticker"] == ticker.upper()) & (events["available_at"] <= signal_time)
    if lookback_start is not None:
        m &= events["available_at"] > lookback_start
    return events[m].sort_values("available_at")
