"""SEC EDGAR tool: point-in-time fundamentals with filing dates.

The single most important PIT data source for FinSentinel:
- companyfacts: every reported XBRL fact (quarterly/annual) carries a `filed`
  date, so a backtest on date T can be restricted to facts with
  `filed <= T` instead of using Finnhub's "latest financials" snapshot.
- submissions: the full filing index (10-K/10-Q/8-K) with filing dates and
  acceptance timestamps, usable as a historical event stream.

No API key required. SEC fair-access policy: max 10 req/s, descriptive
User-Agent mandatory (override with env var SEC_USER_AGENT).
"""
import os
import time
import json
from typing import Any, Dict, Optional

import pandas as pd
import requests
from ..config.paths import SEC_DATA_DIR
from .utils import ToolResult

SEC_BASE_URL = "https://data.sec.gov"
TICKER_MAP_URL = "https://www.sec.gov/files/company_tickers.json"

DATA_DIR = str(SEC_DATA_DIR)
RAW_DIR = os.path.join(DATA_DIR, "raw")

_HEADERS = {
    "User-Agent": os.getenv("SEC_USER_AGENT", "FinSentinel-Research/0.1 (educational student project)"),
    "Accept-Encoding": "gzip, deflate",
}

_ticker_map_cache: Optional[Dict[str, int]] = None

# Fallback map for the current backtest universe: www.sec.gov/files/ 403s
# some environments, but data.sec.gov (which actually serves facts) does not.
_BUILTIN_CIKS = {
    "AAPL": 320193,
    "AMZN": 1018724,
    "BA": 12927,
    "JNJ": 200406,
    "META": 1326801,
    "NFLX": 1065280,
    "TSLA": 1318605,
    "WMT": 104169,
    "NVDA": 1045810,
    "XOM": 34088,
    "MSFT": 789019,
    "GOOGL": 1652044,
    "AVGO": 1730168,
    "AMD": 2488,
    "ORCL": 1341439,
    "JPM": 19617,
    "BAC": 70858,
    "GS": 886982,
    "V": 1403161,
    "UNH": 731766,
    "LLY": 59478,
    "PFE": 78003,
    "PG": 80424,
    "KO": 21344,
    "COST": 909832,
    "MCD": 63908,
    "HD": 354950,
    "CAT": 18230,
    "NEE": 753308,
    "CVX": 93410,
}


def _sec_get(url: str) -> Optional[Any]:
    """GET with SEC-compliant headers; returns parsed JSON or None."""
    try:
        resp = requests.get(url, headers=_HEADERS, timeout=30)
        time.sleep(0.25)  # stay well under the 10 req/s fair-access limit
        resp.raise_for_status()
        return resp.json()
    except requests.exceptions.RequestException as e:
        print(f"[SEC] request failed: {url} -> {e}")
        return None


def resolve_cik(symbol: str) -> Optional[int]:
    """Map a stock symbol to its SEC CIK number.

    Order: on-disk cache -> builtin map -> www.sec.gov ticker file.
    """
    global _ticker_map_cache
    symbol = symbol.upper()
    if _ticker_map_cache is not None:
        return _ticker_map_cache.get(symbol)

    os.makedirs(DATA_DIR, exist_ok=True)
    map_path = os.path.join(DATA_DIR, "ticker_to_cik.json")
    if os.path.exists(map_path):
        try:
            with open(map_path, "r", encoding="utf-8") as f:
                _ticker_map_cache = {k.upper(): int(v) for k, v in json.load(f).items()}
            return _ticker_map_cache.get(symbol)
        except Exception:
            pass

    data = _sec_get(TICKER_MAP_URL)
    if data:
        mapping: Dict[str, int] = {}
        for entry in data.values():
            mapping[str(entry["ticker"]).upper()] = int(entry["cik_str"])
        with open(map_path, "w", encoding="utf-8") as f:
            json.dump(mapping, f)
        _ticker_map_cache = mapping
        return mapping.get(symbol)

    # www.sec.gov unavailable (403 etc.) -> builtin map for the known universe
    print(f"[SEC] ticker map unreachable, using builtin CIK map for {symbol}")
    _ticker_map_cache = dict(_BUILTIN_CIKS)
    return _BUILTIN_CIKS.get(symbol)


def fetch_company_facts(symbol: str) -> ToolResult:
    """Fetch all XBRL facts for a symbol; save raw JSON + flattened parquet.

    The parquet has one row per reported fact:
        symbol, taxonomy, concept, unit, end, val, accn, fy, fp, form,
        filed, frame
    `filed` is the point-in-time key: a fact was only knowable to the
    market on/after its filing date.
    """
    symbol = symbol.upper()
    cik = resolve_cik(symbol)
    if cik is None:
        return ToolResult(success=False, error=f"Cannot resolve CIK for {symbol}")

    facts_url = f"{SEC_BASE_URL}/api/xbrl/companyfacts/CIK{cik:010d}.json"
    data = _sec_get(facts_url)
    if not data:
        return ToolResult(success=False, error=f"Failed to fetch companyfacts for {symbol}")

    os.makedirs(RAW_DIR, exist_ok=True)
    raw_path = os.path.join(RAW_DIR, f"{symbol}_facts.json")
    with open(raw_path, "w", encoding="utf-8") as f:
        json.dump(data, f)

    rows = []
    facts = data.get("facts", {})
    for taxonomy, concepts in facts.items():
        for concept, detail in concepts.items():
            units: Dict[str, list] = detail.get("units", {})
            for unit, entries in units.items():
                for e in entries:
                    rows.append({
                        "symbol": symbol,
                        "taxonomy": taxonomy,
                        "concept": concept,
                        "unit": unit,
                        "end": e.get("end"),
                        "val": e.get("val"),
                        "accn": e.get("accn"),
                        "fy": e.get("fy"),
                        "fp": e.get("fp"),
                        "form": e.get("form"),
                        "filed": e.get("filed"),
                        "frame": e.get("frame"),
                    })
    if not rows:
        return ToolResult(success=False, error=f"No XBRL facts found for {symbol}")

    df = pd.DataFrame(rows)
    df["fetched_at"] = pd.Timestamp.utcnow()
    facts_path = os.path.join(DATA_DIR, f"{symbol}_facts.parquet")
    df.to_parquet(facts_path, index=False)
    print(f"[SEC] {symbol}: {len(df)} facts ({df['filed'].min()} ~ {df['filed'].max()}) -> {facts_path}")
    return ToolResult(success=True, data={"path": facts_path, "rows": len(df)})


def fetch_submissions(symbol: str) -> ToolResult:
    """Fetch the filing index (10-K/10-Q/8-K etc.) for a symbol.

    The parquet has one row per filing with `filing_date` and
    `acceptance_datetime` (the precise moment it became public).
    """
    symbol = symbol.upper()
    cik = resolve_cik(symbol)
    if cik is None:
        return ToolResult(success=False, error=f"Cannot resolve CIK for {symbol}")

    data = _sec_get(f"{SEC_BASE_URL}/submissions/CIK{cik:010d}.json")
    if not data:
        return ToolResult(success=False, error=f"Failed to fetch submissions for {symbol}")

    recent = data.get("filings", {}).get("recent", {})
    if not recent:
        return ToolResult(success=False, error=f"No submissions found for {symbol}")

    n = len(recent.get("accessionNumber", []))
    df = pd.DataFrame({
        "symbol": symbol,
        "form": recent.get("form", []),
        "filing_date": recent.get("filingDate", []),
        "acceptance_datetime": recent.get("acceptanceDateTime", []),
        "report_date": recent.get("reportDate", []),
        "accession_no": recent.get("accessionNumber", []),
        "primary_document": recent.get("primaryDocument", []),
        "size": recent.get("size", []),
    })
    if len(df) != n:
        return ToolResult(success=False, error=f"Inconsistent submissions payload for {symbol}")

    df["fetched_at"] = pd.Timestamp.utcnow()
    path = os.path.join(DATA_DIR, f"{symbol}_submissions.parquet")
    df.to_parquet(path, index=False)
    forms = df["form"].value_counts().head(4).to_dict()
    print(f"[SEC] {symbol}: {len(df)} filings (forms: {forms}) -> {path}")
    return ToolResult(success=True, data={"path": path, "rows": len(df)})
