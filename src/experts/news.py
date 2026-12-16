"""News Expert: sign of the NLP ``trend_direction`` feature, shifted one day for PIT safety.

Reuses the 7 NLP features the News Intelligence agent already wrote to the
per-symbol daily CSVs — no LLM is re-run here. ``trend_direction`` is the only
directional source; ``price_impact_potential`` is recorded as ``raw_score``
(strength/evidence) and never changes the sign. A day with no relevant news
(``news_relevance`` missing or 0) is ``available=False`` — it is NOT a neutral
HOLD.

**Point-in-time rule (conservative T+1 shift).** The historical NLP features are
only date-level aggregates: a row labeled ``date = T`` summarizes the news window
``[T open, next-trading-day open)`` (see ``finnhub_tool`` news-range
calculation), with no saved source-article IDs or timestamps. The full window is
not provably known at T's close. A legacy row is therefore eligible only on the
first trading day strictly after its CSV date, including when the CSV date is a
holiday. The signal event is emitted once; the separate active-state layer may
keep it valid for its frozen horizon. This is a conservative date-level rule,
not a claim of article-level provenance.
"""
from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Optional, Tuple

import pandas as pd

from ..config.paths import CSV_OUTPUT_DIR
from .signal import EXPERT_NEWS, ExpertSignal, feature_and_signal_time

SIGNAL_VERSION = "news_nlp_trend_direction_v2"

FEATURE_COLUMNS = [
    "date",
    "symbol",
    "news_relevance",
    "trend_direction",
    "price_impact_potential",
]


def _sign(x: float) -> int:
    if x > 0:
        return 1
    if x < 0:
        return -1
    return 0


def _next_trading_day(source: pd.Timestamp, dates: List[pd.Timestamp]) -> Optional[pd.Timestamp]:
    """First supplied trading date strictly after a CSV row's calendar date."""
    return next((d for d in dates if d > source), None)


def load_news_features(csv_dir=CSV_OUTPUT_DIR) -> pd.DataFrame:
    """Concatenate the NLP feature columns of every per-symbol daily CSV.

    Returns one row per analyzed ``(symbol, date)`` with a normalized ``date``
    index and the three columns the News expert reads. Symbols or columns that
    are absent simply contribute nothing.
    """
    frames = []
    for p in sorted(Path(csv_dir).glob("daily_analysis_*.csv")):
        df = pd.read_csv(p)
        if not {"date", "symbol", "trend_direction"}.issubset(df.columns):
            continue
        keep = [c for c in FEATURE_COLUMNS if c in df.columns]
        frames.append(df[keep])
    if not frames:
        return pd.DataFrame(columns=FEATURE_COLUMNS)

    out = pd.concat(frames, ignore_index=True)
    out["date"] = pd.to_datetime(out["date"], errors="coerce").dt.normalize()
    out["symbol"] = out["symbol"].astype(str).str.upper()
    return out.dropna(subset=["date"]).reset_index(drop=True)


class NewsExpert:
    """Per-day news signal derived solely from already-produced NLP features."""

    def __init__(self, features: Optional[pd.DataFrame] = None) -> None:
        self.signal_version = SIGNAL_VERSION
        self._lookup: Dict[Tuple[str, pd.Timestamp], dict] = {}
        if features is None or features.empty:
            return
        for _, r in features.iterrows():
            self._lookup[(str(r["symbol"]).upper(), pd.Timestamp(r["date"]).normalize())] = {
                "news_relevance": r.get("news_relevance"),
                "trend_direction": r.get("trend_direction"),
                "price_impact_potential": r.get("price_impact_potential"),
            }

    def build(self, symbol: str, dates: List[pd.Timestamp]) -> List[ExpertSignal]:
        out: List[ExpertSignal] = []
        sym = symbol.upper()
        ordered = sorted(pd.Timestamp(d).normalize() for d in dates)
        eligible: Dict[pd.Timestamp, List[Tuple[pd.Timestamp, dict]]] = {}
        for (row_sym, source), row in self._lookup.items():
            if row_sym != sym:
                continue
            target = _next_trading_day(source, ordered)
            if target is not None:
                eligible.setdefault(target, []).append((source, row))
        for d in dates:
            d = pd.Timestamp(d)
            feat, sig_time = feature_and_signal_time(d)

            # Conservative T+1: the signal for news row T is only known at T+1.
            source_rows = eligible.get(d.normalize(), [])
            # Two date-level aggregates cannot be safely merged or preferred.
            src, row = source_rows[0] if len(source_rows) == 1 else (None, None)

            if row is None:
                evidence = (
                    [f"ambiguous_provenance:{sym}:{d.date().isoformat()}"]
                    if len(source_rows) > 1 else []
                )
                out.append(
                    ExpertSignal(
                        expert_id=EXPERT_NEWS,
                        symbol=sym,
                        date=d,
                        feature_as_of=feat,
                        signal_generated_at=sig_time,
                        signal=0,
                        available=False,
                        signal_version=self.signal_version,
                        evidence_ids=evidence,
                    )
                )
                continue

            relevance = row["news_relevance"]
            trend = row["trend_direction"]
            if pd.isna(relevance) or pd.isna(trend) or float(relevance) == 0.0:
                # No relevant news -> unavailable, never a fabricated HOLD.
                out.append(
                    ExpertSignal(
                        expert_id=EXPERT_NEWS,
                        symbol=sym,
                        date=d,
                        feature_as_of=feat,
                        signal_generated_at=sig_time,
                        signal=0,
                        available=False,
                        signal_version=self.signal_version,
                    )
                )
                continue

            signal = _sign(float(trend))
            impact = row["price_impact_potential"]
            out.append(
                ExpertSignal(
                    expert_id=EXPERT_NEWS,
                    symbol=sym,
                    date=d,
                    feature_as_of=feat,
                    signal_generated_at=sig_time,
                    signal=signal,
                    available=True,
                    signal_version=self.signal_version,
                    raw_score=float(impact) if not pd.isna(impact) else None,
                    evidence_ids=[f"nlp_features:{sym}:{src.date().isoformat()}"],
                )
            )
        return out
