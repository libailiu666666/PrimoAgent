"""Validate Alpha Vantage acquisition outputs with a machine-readable exit code.

The validator is read-only unless ``--report`` is supplied.  It checks raw
window coverage, provider error payloads, unresolved 1,000-row truncation,
normalized-news completeness and PIT timestamps, transcript integrity, and
API-key leakage in JSON artifacts.

Examples:
    python scripts/quality/verify_alpha_vantage.py
    python scripts/quality/verify_alpha_vantage.py --expected-start 2023-01-01
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pandas as pd
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.config.paths import ALPHA_VANTAGE_DATA_DIR, ENV_PATH


CORE_SYMBOLS = ["AAPL", "AMZN", "BA", "JNJ", "META", "NFLX", "TSLA", "WMT"]
RAW_NAME = re.compile(r"^(?P<symbol>[A-Z.]+)_(?P<start>\d{8})_(?P<end>\d{8})\.json$")
PROVIDER_ERROR_KEYS = ("Error Message", "Information", "Note")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--symbols", nargs="+", default=CORE_SYMBOLS)
    parser.add_argument("--expected-start", default="2024-01-01")
    parser.add_argument("--expected-end", default="2024-12-31")
    parser.add_argument("--quarters", nargs="*", default=["2025Q1"])
    parser.add_argument("--report", type=Path)
    return parser.parse_args()


def _intervals_cover(intervals: list[tuple[date, date]], start: date, end: date) -> bool:
    cursor = start
    for left, right in sorted(intervals):
        if right < cursor:
            continue
        if left > cursor:
            return False
        cursor = max(cursor, right + timedelta(days=1))
        if cursor > end:
            return True
    return cursor > end


def _raw_news() -> tuple[dict[str, list[dict[str, Any]]], list[str]]:
    windows: dict[str, list[dict[str, Any]]] = {}
    errors: list[str] = []
    for path in sorted((ALPHA_VANTAGE_DATA_DIR / "raw" / "news").glob("*.json")):
        match = RAW_NAME.match(path.name)
        if not match:
            errors.append(f"unrecognized raw news filename: {path.name}")
            continue
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            errors.append(f"invalid JSON {path.name}: {type(exc).__name__}")
            continue
        provider_errors = [key for key in PROVIDER_ERROR_KEYS if payload.get(key)]
        if provider_errors:
            errors.append(f"provider error payload {path.name}: {','.join(provider_errors)}")
        symbol = match.group("symbol")
        windows.setdefault(symbol, []).append({
            "path": path,
            "start": date.fromisoformat(
                f"{match.group('start')[:4]}-{match.group('start')[4:6]}-{match.group('start')[6:]}"
            ),
            "end": date.fromisoformat(
                f"{match.group('end')[:4]}-{match.group('end')[4:6]}-{match.group('end')[6:]}"
            ),
            "rows": len(payload.get("feed", []) or []),
        })
    return windows, errors


def _has_finer_coverage(window: dict[str, Any], all_windows: list[dict[str, Any]]) -> bool:
    finer = [
        (item["start"], item["end"])
        for item in all_windows
        if item["path"] != window["path"]
        and item["start"] >= window["start"]
        and item["end"] <= window["end"]
    ]
    return _intervals_cover(finer, window["start"], window["end"])


def validate(args: argparse.Namespace) -> dict[str, Any]:
    symbols = [symbol.upper() for symbol in args.symbols]
    expected_start = date.fromisoformat(args.expected_start)
    expected_end = date.fromisoformat(args.expected_end)
    if expected_end < expected_start:
        raise SystemExit("--expected-end must be on or after --expected-start")

    raw_windows, raw_errors = _raw_news()
    failures = list(raw_errors)
    advisories: list[str] = []
    news_summary: dict[str, Any] = {}

    for symbol in symbols:
        windows = raw_windows.get(symbol, [])
        intervals = [(item["start"], item["end"]) for item in windows]
        if not _intervals_cover(intervals, expected_start, expected_end):
            failures.append(
                f"{symbol}: raw cache does not cover {expected_start}..{expected_end}"
            )
        for window in windows:
            if window["rows"] >= 1000:
                if _has_finer_coverage(window, windows):
                    advisories.append(
                        f"{symbol}: capped window {window['path'].name} is superseded by finer windows"
                    )
                else:
                    failures.append(
                        f"{symbol}: unresolved capped window {window['path'].name}"
                    )

        path = ALPHA_VANTAGE_DATA_DIR / "news" / f"{symbol}_news.parquet"
        if not path.exists():
            failures.append(f"{symbol}: normalized news parquet missing")
            continue
        frame = pd.read_parquet(path)
        published = pd.to_datetime(frame["published_at"], utc=True, errors="coerce")
        retrieved = pd.to_datetime(frame["retrieved_at"], utc=True, errors="coerce")
        duplicates = int(
            frame.duplicated(["symbol", "published_at", "url", "title"]).sum()
        )
        core_missing = int(frame[["symbol", "published_at", "title", "url"]].isna().sum().sum())
        core_missing += int(frame["title"].astype(str).str.strip().eq("").sum())
        core_missing += int(frame["url"].astype(str).str.strip().eq("").sum())
        invalid_time = int(published.isna().sum() + retrieved.isna().sum())
        retrieved_before_published = int((retrieved < published).fillna(False).sum())
        window_start = pd.to_datetime(frame["window_start"], errors="coerce").dt.date
        window_end = pd.to_datetime(frame["window_end"], errors="coerce").dt.date
        published_date = published.dt.date
        outside_window = int(
            ((published_date < window_start) | (published_date > window_end)).fillna(False).sum()
        )
        metrics = {
            "rows": len(frame),
            "start": str(published.min().date()) if published.notna().any() else None,
            "end": str(published.max().date()) if published.notna().any() else None,
            "duplicates": duplicates,
            "core_missing": core_missing,
            "invalid_timestamps": invalid_time,
            "retrieved_before_published": retrieved_before_published,
            "published_outside_window": outside_window,
        }
        news_summary[symbol] = metrics
        for key in (
            "duplicates", "core_missing", "invalid_timestamps",
            "retrieved_before_published", "published_outside_window",
        ):
            if metrics[key]:
                failures.append(f"{symbol}: {key}={metrics[key]}")

    transcript_path = (
        ALPHA_VANTAGE_DATA_DIR / "transcripts" / "transcript_segments.parquet"
    )
    transcript_summary: dict[str, Any] = {"rows": 0}
    if not transcript_path.exists():
        failures.append("transcript_segments.parquet missing")
    else:
        transcripts = pd.read_parquet(transcript_path)
        transcript_summary = {
            "rows": len(transcripts),
            "duplicates": int(
                transcripts.duplicated(["symbol", "quarter", "segment_index"]).sum()
            ),
            "empty_content": int(transcripts["content"].fillna("").str.strip().eq("").sum()),
            "invalid_retrieved_at": int(
                pd.to_datetime(transcripts["retrieved_at"], utc=True, errors="coerce").isna().sum()
            ),
        }
        for symbol in symbols:
            for quarter in args.quarters:
                count = int(
                    ((transcripts["symbol"] == symbol) & (transcripts["quarter"] == quarter)).sum()
                )
                if count == 0:
                    failures.append(f"{symbol}: transcript missing for {quarter}")
        for key in ("duplicates", "empty_content", "invalid_retrieved_at"):
            if transcript_summary[key]:
                failures.append(f"transcripts: {key}={transcript_summary[key]}")

    load_dotenv(ENV_PATH)
    api_key = os.getenv("ALPHA_VANTAGE_API_KEY", "").strip()
    secret_occurrences = 0
    if api_key:
        for path in ALPHA_VANTAGE_DATA_DIR.rglob("*.json"):
            secret_occurrences += path.read_text(
                encoding="utf-8", errors="ignore"
            ).count(api_key)
    if secret_occurrences:
        failures.append(f"API key occurrences in JSON artifacts: {secret_occurrences}")

    result = {
        "passed": not failures,
        "expected_coverage": [str(expected_start), str(expected_end)],
        "symbols": symbols,
        "news": news_summary,
        "transcripts": transcript_summary,
        "secret_occurrences": secret_occurrences,
        "advisories": advisories,
        "failures": failures,
    }
    return result


def _write_report(path: Path, result: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        "# Alpha Vantage acquisition validation",
        "",
        f"Status: **{'PASS' if result['passed'] else 'FAIL'}**",
        f"Expected raw coverage: {' — '.join(result['expected_coverage'])}",
        f"API-key occurrences in JSON artifacts: {result['secret_occurrences']}",
        "",
        "| Symbol | Rows | Coverage | Duplicates | Core missing | Bad timestamps | Outside window |",
        "|---|---:|---|---:|---:|---:|---:|",
    ]
    for symbol, metrics in result["news"].items():
        lines.append(
            f"| {symbol} | {metrics['rows']:,} | {metrics['start']} — {metrics['end']} | "
            f"{metrics['duplicates']} | {metrics['core_missing']} | "
            f"{metrics['invalid_timestamps']} | {metrics['published_outside_window']} |"
        )
    lines += ["", "## Advisories", ""]
    lines += [f"- {item}" for item in result["advisories"]] or ["- None"]
    lines += ["", "## Failures", ""]
    lines += [f"- {item}" for item in result["failures"]] or ["- None"]
    path.write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    args = parse_args()
    result = validate(args)
    if args.report:
        _write_report(args.report, result)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
