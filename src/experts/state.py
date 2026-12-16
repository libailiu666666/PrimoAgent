"""Deterministic daily active states derived from immutable ExpertSignal events.

Validity intervals are half-open upper bounds: [valid_from, valid_until).
A newer admissible event can supersede a state before that bound. A missing
daily News event never erases an unexpired News state; a missing monthly
Fundamental decision does replace the prior month's target allocation state.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import pandas as pd

from .signal import EXPERT_FUNDAMENTAL, EXPERT_IDS, EXPERT_NEWS, EXPERT_TECHNICAL, feature_and_signal_time

STATE_VERSION = "expert_active_state_v1_news5"
NEWS_VALID_TRADING_DAYS = 5
STATE_COLUMNS = [
    "expert_id", "symbol", "date", "feature_as_of", "signal", "raw_score",
    "raw_confidence", "available", "signal_version", "source_signal_date",
    "source_signal_generated_at", "source_signal_version", "valid_from",
    "valid_until", "age_trading_days", "regime_at_source",
    "regime_at_feature_as_of", "regime_threshold_version", "state_version",
    "carried_forward", "state_reason",
]


@dataclass(frozen=True)
class ExpertState:
    expert_id: str
    symbol: str
    date: pd.Timestamp
    feature_as_of: pd.Timestamp
    signal: int
    raw_score: Optional[float]
    raw_confidence: Optional[float]
    available: bool
    signal_version: Optional[str]
    source_signal_date: Optional[pd.Timestamp]
    source_signal_generated_at: Optional[pd.Timestamp]
    source_signal_version: Optional[str]
    valid_from: Optional[pd.Timestamp]
    valid_until: Optional[pd.Timestamp]
    age_trading_days: Optional[int]
    regime_at_source: str
    regime_at_feature_as_of: str
    regime_threshold_version: str
    state_version: str
    carried_forward: bool
    state_reason: str

    def __post_init__(self) -> None:
        if self.signal not in (-1, 0, 1):
            raise ValueError("state signal must be -1/0/+1")
        if not self.available and self.signal != 0:
            raise ValueError("unavailable state must not carry a directional signal")
        if self.source_signal_generated_at is not None and self.source_signal_generated_at > self.feature_as_of:
            raise ValueError("future source signal cannot enter an earlier state")

    def to_record(self) -> dict:
        return {column: getattr(self, column) for column in STATE_COLUMNS}


def _calendar(trading_calendar) -> list[pd.Timestamp]:
    dates = [pd.Timestamp(d).normalize() for d in trading_calendar]
    if any(d.tzinfo is not None for d in dates):
        raise ValueError("trading_calendar must contain naive trading dates")
    if dates != sorted(set(dates)):
        raise ValueError("trading_calendar must be sorted and unique")
    return dates


def _frame(expert_signals) -> pd.DataFrame:
    if isinstance(expert_signals, pd.DataFrame):
        return expert_signals.copy()
    return pd.DataFrame([s.to_record() for s in expert_signals])


def _optional_float(value) -> Optional[float]:
    return None if value is None or pd.isna(value) else float(value)


def _build_pair(
    expert_id: str,
    symbol: str,
    event_rows: dict[pd.Timestamp, dict],
    dates: list[pd.Timestamp],
    regime_by_date: dict[pd.Timestamp, str],
) -> list[ExpertState]:
    out: list[ExpertState] = []
    active: Optional[dict] = None
    active_index: Optional[int] = None
    monthly_indices = [i for i, d in enumerate(dates) if i == 0 or (d.year, d.month) != (dates[i - 1].year, dates[i - 1].month)]
    next_monthly = {i: monthly_indices[k + 1] if k + 1 < len(monthly_indices) else None for k, i in enumerate(monthly_indices)}

    for i, d in enumerate(dates):
        feat, _ = feature_and_signal_time(d)
        event = event_rows.get(d)
        if event is not None:
            generated = pd.Timestamp(event["signal_generated_at"])
            if generated > feat:
                event = None
        reason = "missing_source"
        marker = False
        if expert_id == EXPERT_TECHNICAL:
            active, active_index = event, i if event is not None else None
            reason = "new_signal" if event is not None and bool(event["available"]) else "insufficient_history"
        elif expert_id == EXPERT_FUNDAMENTAL:
            if i in next_monthly:
                active, active_index = event, i if event is not None else None
            if active is not None:
                reason = "new_signal" if bool(active["available"]) and active_index == i else (
                    "carried_forward" if bool(active["available"]) else "missing_source"
                )
        else:
            if event is not None:
                ids = event.get("evidence_ids")
                marker = any(str(x).startswith("ambiguous_provenance:") for x in ids) if isinstance(ids, (list, tuple)) else False
                if bool(event["available"]):
                    active, active_index = event, i
            if active is not None and active_index is not None:
                reason = "new_signal" if active_index == i else "carried_forward"
            elif marker:
                reason = "ambiguous_provenance"

        expired = expert_id == EXPERT_NEWS and active_index is not None and i - active_index >= NEWS_VALID_TRADING_DAYS
        if expired:
            reason = "expired"
        usable = active is not None and bool(active["available"]) and not expired
        source_date = pd.Timestamp(active["date"]).normalize() if active is not None else None
        generated_at = pd.Timestamp(active["signal_generated_at"]) if active is not None else None
        if active is None or active_index is None:
            valid_from = valid_until = None
            age = None
        else:
            valid_from = pd.Timestamp(active["feature_as_of"])
            if expert_id == EXPERT_TECHNICAL:
                end_index = active_index + 1
            elif expert_id == EXPERT_FUNDAMENTAL:
                end_index = next_monthly[active_index]
            else:
                end_index = active_index + NEWS_VALID_TRADING_DAYS
            valid_until = feature_and_signal_time(dates[end_index])[0] if end_index is not None and end_index < len(dates) else None
            age = i - active_index
        out.append(ExpertState(
            expert_id=expert_id, symbol=symbol, date=d, feature_as_of=feat,
            signal=int(active["signal"]) if usable else 0,
            raw_score=_optional_float(active.get("raw_score")) if active is not None and usable else None,
            raw_confidence=_optional_float(active.get("raw_confidence")) if active is not None and usable else None,
            available=bool(usable),
            signal_version=str(active["signal_version"]) if active is not None else None,
            source_signal_date=source_date,
            source_signal_generated_at=generated_at,
            source_signal_version=str(active["signal_version"]) if active is not None else None,
            valid_from=valid_from, valid_until=valid_until, age_trading_days=age,
            regime_at_source=str(active.get("regime_at_signal") or "") if active is not None else "",
            regime_at_feature_as_of=regime_by_date.get(d, ""),
            regime_threshold_version=str(active.get("regime_threshold_version") or "") if active is not None else "",
            state_version=STATE_VERSION,
            carried_forward=bool(usable and active_index != i),
            state_reason=reason,
        ))
    return out


def build_daily_expert_states(expert_signals, trading_calendar) -> pd.DataFrame:
    """Resolve each expert/symbol for every supplied trading date, without fusion."""
    dates = _calendar(trading_calendar)
    frame = _frame(expert_signals)
    if frame.empty or not dates:
        return pd.DataFrame(columns=STATE_COLUMNS)
    frame["date"] = pd.to_datetime(frame["date"]).dt.normalize()
    frame["symbol"] = frame["symbol"].astype(str).str.upper()
    frame = frame[frame["date"].isin(dates)]
    if frame.duplicated(["expert_id", "symbol", "date"]).any():
        raise ValueError("multiple signal events for the same expert/symbol/date")
    regime_by_date = {}
    for row in frame.sort_values(["date", "expert_id", "symbol"]).to_dict("records"):
        regime_by_date.setdefault(row["date"], str(row.get("regime_at_signal") or ""))
    states = []
    for (expert_id, symbol), group in frame.groupby(["expert_id", "symbol"], sort=True):
        if expert_id not in EXPERT_IDS:
            raise ValueError(f"unknown expert: {expert_id}")
        events = {row["date"]: row for row in group.to_dict("records")}
        states.extend(_build_pair(expert_id, symbol, events, dates, regime_by_date))
    return pd.DataFrame([s.to_record() for s in states], columns=STATE_COLUMNS)


def resolve_expert_state(expert_signals, expert_id, symbol, feature_as_of, trading_calendar) -> ExpertState:
    """Return one daily state at the supplied T-close cut."""
    dates = _calendar(trading_calendar)
    cut = pd.Timestamp(feature_as_of)
    matches = [d for d in dates if feature_and_signal_time(d)[0] == cut]
    if len(matches) != 1:
        raise ValueError("feature_as_of must equal a supplied trading-day close")
    frame = _frame(expert_signals)
    if frame.empty:
        return _build_pair(expert_id, symbol.upper(), {}, dates, {})[dates.index(matches[0])]
    frame["date"] = pd.to_datetime(frame["date"]).dt.normalize()
    if frame.duplicated(["expert_id", "symbol", "date"]).any():
        raise ValueError("multiple signal events for the same expert/symbol/date")
    regime_by_date = {}
    for row in frame.sort_values(["date", "expert_id", "symbol"]).to_dict("records"):
        regime_by_date.setdefault(row["date"], str(row.get("regime_at_signal") or ""))
    subset = frame[(frame["expert_id"] == expert_id) & (frame["symbol"].astype(str).str.upper() == symbol.upper())]
    events = {row["date"]: row for row in subset.to_dict("records")}
    return _build_pair(expert_id, symbol.upper(), events, dates, regime_by_date)[dates.index(matches[0])]
