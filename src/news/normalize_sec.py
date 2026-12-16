"""Normalize SEC submissions (filings) into the unified news_events schema.

Only the high-signal forms enter the event stream: 8-K (material corporate
events), 10-K (annual report), 10-Q (quarterly report). Bank prospectus spam
(424B2/FWP) is deliberately excluded.

EDGAR acceptance_datetime is US Eastern time when stored without a timezone
marker; strings ending in Z/+00:00 are already UTC.
"""
from __future__ import annotations

import re
import pandas as pd

from ..config.paths import SEC_DATA_DIR
from ..tools.sec_edgar_tool import _BUILTIN_CIKS
from .schema import empty_events_df, make_id, raw_hash

SEC_DIR = SEC_DATA_DIR
INCLUDED_FORMS = {"8-K", "10-K", "10-Q"}


def _parse_acceptance_utc(raw) -> pd.Timestamp:
    s = str(raw).strip().replace("T", " ")
    if s.endswith("Z"):
        return pd.Timestamp(s.replace("Z", "") + "+00:00").tz_convert("UTC")
    if "+00:00" in s or "-00:00" in s:
        return pd.Timestamp(s).tz_convert("UTC")
    # naive -> EDGAR acceptance is US Eastern
    return pd.Timestamp(s).tz_localize("America/New_York").tz_convert("UTC")


def _sec_url(cik: int, accession_no: str, primary_doc: str) -> str:
    acc = re.sub(r"-", "", accession_no)
    return f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc}/{primary_doc}"


def normalize_sec(retrieved_at: pd.Timestamp) -> pd.DataFrame:
    out = empty_events_df()
    frames = []
    for p in sorted(SEC_DIR.glob("*_submissions.parquet")):
        symbol = p.stem.replace("_submissions", "")
        cik = _BUILTIN_CIKS.get(symbol, 0)
        df = pd.read_parquet(p)
        df = df[df["form"].isin(INCLUDED_FORMS)]
        for _, r in df.iterrows():
            pub = _parse_acceptance_utc(r["acceptance_datetime"])
            form = str(r["form"]).upper()
            period = str(r.get("report_date") or "")
            title = f"{symbol} filed {form}" + (f" (period {period})" if period and period != "nan" else "")
            url = _sec_url(cik, str(r["accession_no"]), str(r["primary_document"]))
            h = raw_hash("sec", title, pub, url)
            frames.append({
                "id": make_id(h),
                "ticker": symbol,
                "provider": "sec",
                "event_kind": "filing",
                "form_type": form,
                "title": title,
                "summary": "",
                "source": "SEC EDGAR",
                "url": url,
                "published_at": pub,
                "available_at": pub,   # acceptance moment = exactly when public
                "retrieved_at": retrieved_at,
                "source_quality": 3,   # Tier A by definition
                "event_type": "filing",
                "raw_hash": h,
                "duplicate_group_id": "",
                "is_primary": pd.NA,
                "source_count": 1,
            })
    if frames:
        out = pd.DataFrame(frames)
    return out
