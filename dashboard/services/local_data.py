"""Read-only access to repository artifacts and imported handoff files."""
import json
from functools import lru_cache
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parent
HANDOFF = ROOT / "handoff"
PRIORITY = ["META", "AAPL", "MSFT", "TSLA", "AMZN", "GOOGL"]
COMPANIES = dict(zip(PRIORITY, ["Meta Platforms", "Apple", "Microsoft", "Tesla", "Amazon", "Alphabet"]))


@lru_cache(maxsize=96)
def json_file(path, updated=None):
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8-sig"))


def read_json(path):
    return json_file(path, path.stat().st_mtime_ns) if path.is_file() else None


def csv_file(path, **kwargs):
    return pd.read_csv(path, **kwargs) if path.is_file() else pd.DataFrame()


def symbols():
    extra = {p.stem.removesuffix("_ohlcv") for p in (HANDOFF / "prices").glob("*_ohlcv.csv")}
    extra |= {p.stem.removeprefix("daily_analysis_") for p in (REPO / "output/csv").glob("daily_analysis_*.csv")}
    return PRIORITY + sorted(extra - set(PRIORITY))


def signals(symbol):
    return csv_file(REPO / "output/csv" / f"daily_analysis_{symbol}.csv", dtype={"date": str})


def market(symbol):
    frame = csv_file(HANDOFF / "prices" / f"{symbol}_ohlcv.csv", dtype={"date": str})
    if frame.empty:
        frame = signals(symbol).reindex(columns=["date", "close"]).dropna()
    if frame.empty:
        return frame
    return frame.sort_values("date").drop_duplicates("date").reset_index(drop=True)


def add_indicators(frame, *, as_of):
    """Keep raw prices and calculate studies on the share basis known by as_of."""
    frame = frame.loc[frame["date"] <= as_of].sort_values("date", kind="stable")
    frame = frame.drop_duplicates("date", keep="last").reset_index(drop=True)
    factors = pd.Series(float("nan"), index=frame.index, dtype=float)
    for field in ("split_factor", "splitFactor"):
        if field in frame:
            candidate = pd.to_numeric(frame[field], errors="coerce")
            factors = factors.fillna(candidate.where(candidate.gt(0) & candidate.lt(float("inf"))))
    # The split day already trades in the new share units. Adjust only earlier rows.
    split_after = factors.fillna(1.0).iloc[::-1].cumprod().iloc[::-1].shift(-1, fill_value=1.0)
    for field in ("open", "high", "low", "close"):
        if field in frame:
            frame[f"pit_{field}"] = pd.to_numeric(frame[field], errors="coerce") / split_after
    close = frame["pit_close"]
    frame["sma20"] = close.rolling(20).mean()
    frame["sma50"] = close.rolling(50).mean()
    frame["macd"] = close.ewm(span=12, adjust=False).mean() - close.ewm(span=26, adjust=False).mean()
    frame["macd_signal"] = frame["macd"].ewm(span=9, adjust=False).mean()
    change = close.diff()
    gains = change.clip(lower=0).ewm(alpha=1/14, adjust=False, min_periods=14).mean()
    losses = (-change.clip(upper=0)).ewm(alpha=1/14, adjust=False, min_periods=14).mean()
    frame["rsi"] = 100 * gains / (gains + losses)
    frame["daily_change"] = close.pct_change(fill_method=None)
    return frame


def regimes():
    data = csv_file(HANDOFF / "trading/regime_daily.csv", usecols=["date", "regime"])
    return dict(zip(data["date"], data["regime"])) if not data.empty else {}


def cases():
    return (read_json(HANDOFF / "safety/defense_cases.json") or {}).get("cases", [])


def events():
    gold = read_json(HANDOFF / "safety/gold_events.json") or []
    prices = csv_file(HANDOFF / "safety/event_level_results.csv")
    columns = ["event_id", "ticker", "title", "known_at", "event_type", "event_status", "severity", "source_url"]
    frame = pd.DataFrame.from_records(gold, columns=columns).drop_duplicates("event_id")
    return frame.merge(prices[["event_id", "T0", "car_01", "car_05", "car_020"]], on="event_id", how="left") if not prices.empty else frame


def case_studies():
    return read_json(HANDOFF / "safety/case_study_results.json") or []


def passports():
    paths = sorted((REPO / "output/decision_passports/v1/passports").glob("*.json"))
    records = {}
    for path in paths:
        for item in read_json(path) or []:
            records[item["passport_id"]] = item
    for path in sorted((HANDOFF / "replays").glob("*.json")):
        replay = read_json(path)
        item = replay["passport"]
        records[item["passport_id"]] = {**item, "replay_label": path.stem, "replay": {
            key: replay.get(key) for key in ("reproducible", "pit_ok", "constraints_ok", "mismatches")
        }}
    return records


def nav_archive():
    return read_json(HANDOFF / "trading/frontend_ready_nav_series_10bps.json") or {}


def paired_risk():
    return csv_file(HANDOFF / "trading/paired_risk_decisions_10bps.csv")
