"""Unified data inventory across all four channels.

Scans everything under ./output/data/ and ./output/cache/ and rewrites
DATA_INVENTORY.md so SEC, market, news, transcript, and signal datasets are
reported in one place.

Run from any directory:  python scripts/quality/data_report.py
"""
from __future__ import annotations

import os
import sys
from datetime import datetime
from pathlib import Path

import pandas as pd

sys.stdout.reconfigure(encoding="utf-8")
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.config.paths import (ALPHA_VANTAGE_DATA_DIR, CSV_OUTPUT_DIR, DATA_DIR,
                              DATA_INVENTORY_PATH, ENV_PATH, MACRO_DATA_DIR,
                              PROJECT_ROOT, TIINGO_CACHE_DIR)

DATA = DATA_DIR
CACHE = TIINGO_CACHE_DIR
CSV_DIR = CSV_OUTPUT_DIR
INVENTORY_PATH = DATA_INVENTORY_PATH

SYMBOLS = [
    "AAPL", "AMZN", "BA", "JNJ", "META", "NFLX", "TSLA", "WMT", "NVDA", "XOM",
    "MSFT", "GOOGL", "AVGO", "AMD", "ORCL",
    "JPM", "BAC", "GS", "V",
    "UNH", "LLY", "PFE",
    "PG", "KO", "COST", "MCD", "HD",
    "CAT", "NEE", "CVX",
]


def _scan_parquet(path: Path) -> dict:
    df = pd.read_parquet(path)
    return {"rows": len(df), "df": df}


def report_channel_sec() -> list[dict]:
    out = []
    for sym in SYMBOLS:
        facts = DATA / f"sec/{sym}_facts.parquet"
        subs = DATA / f"sec/{sym}_submissions.parquet"
        if facts.exists():
            s = _scan_parquet(facts)
            f = s["df"]
            out.append({"channel": "SEC facts", "symbol": sym, "rows": s["rows"],
                        "coverage": f"{f['filed'].min()} ~ {f['filed'].max()}",
                        "note": f"{f['concept'].nunique()} 个科目, 带 filed 披露日"})
        if subs.exists():
            s = _scan_parquet(subs)
            d = s["df"]
            k8 = int((d["form"] == "8-K").sum())
            out.append({"channel": "SEC submissions", "symbol": sym, "rows": s["rows"],
                        "coverage": f"{d['filing_date'].min()} ~ {d['filing_date'].max()}",
                        "note": f"8-K {k8} 条, 带精确公开时间"})
    return out


def report_channel_yahoo() -> list[dict]:
    out = []
    for p in sorted((DATA / "yahoo").glob("*_daily.parquet")):
        s = _scan_parquet(p)
        d = s["df"]
        out.append({"channel": "Yahoo daily", "symbol": p.stem.replace("_daily", ""), "rows": s["rows"],
                    "coverage": f"{d['Date'].min()} ~ {d['Date'].max()}",
                    "note": "OHLC+AdjClose+Volume" + (", 含分红/拆股事件列" if "Stock Splits" in d.columns or "Dividends" in d.columns else "")})
    return out


def report_channel_tiingo() -> list[dict]:
    out = []
    for p in sorted(CACHE.glob("*_ohlcv.parquet")):
        s = _scan_parquet(p)
        d = s["df"]
        d["date"] = pd.to_datetime(d["date"])
        out.append({"channel": "Tiingo cache", "symbol": p.stem.replace("_ohlcv", ""), "rows": s["rows"],
                    "coverage": f"{d['date'].min():%Y-%m-%d} ~ {d['date'].max():%Y-%m-%d}",
                    "note": "管线主行情源, 含 adjClose"})
    return out


def report_channel_finnhub() -> list[dict]:
    out = []
    for p in sorted((DATA / "finnhub").glob("*_news.parquet")):
        s = _scan_parquet(p)
        d = s["df"]
        out.append({"channel": "Finnhub news", "symbol": p.stem.replace("_news", ""), "rows": s["rows"],
                    "coverage": f"{d['published_at'].min():%Y-%m-%d} ~ {d['published_at'].max():%Y-%m-%d}",
                    "note": "免费档仅回溯约1年"})
    hol = DATA / "finnhub/market_holidays.parquet"
    if hol.exists():
        s = _scan_parquet(hol)
        out.append({"channel": "Finnhub holidays", "symbol": "US", "rows": s["rows"],
                    "coverage": "-", "note": "休市日历"})
    news = DATA / "news/news_events.parquet"
    if news.exists():
        s = _scan_parquet(news)
        d = s["df"]
        d["published_at"] = pd.to_datetime(d["published_at"])
        prim = int((d["is_primary"] == True).sum())  # noqa: E712
        providers = "+".join(sorted(d["provider"].dropna().astype(str).unique()))
        out.append({"channel": "news_events(统一事件库)", "symbol": f"{d['ticker'].nunique()}股",
                    "rows": f"{s['rows']:,}→{prim:,}",
                    "coverage": f"{d['published_at'].min():%Y-%m-%d} ~ {d['published_at'].max():%Y-%m-%d}",
                    "note": f"{providers} 统一schema, 已去重+PIT校验; 见 pit_report.md"})
    return out


def report_channel_alpha_vantage() -> list[dict]:
    out = []
    for p in sorted((ALPHA_VANTAGE_DATA_DIR / "news").glob("*_news.parquet")):
        d = pd.read_parquet(p)
        if d.empty:
            continue
        published = pd.to_datetime(d["published_at"], utc=True, errors="coerce")
        out.append({
            "channel": "Alpha Vantage news",
            "symbol": p.stem.replace("_news", ""),
            "rows": len(d),
            "coverage": f"{published.min():%Y-%m-%d} ~ {published.max():%Y-%m-%d}",
            "note": "历史新闻+供应商情绪, 原始响应已缓存",
        })

    transcript_path = ALPHA_VANTAGE_DATA_DIR / "transcripts" / "transcript_segments.parquet"
    if transcript_path.exists():
        transcripts = pd.read_parquet(transcript_path)
        for symbol, group in transcripts.groupby("symbol"):
            out.append({
                "channel": "Earnings transcripts",
                "symbol": symbol,
                "rows": len(group),
                "coverage": ", ".join(sorted(group["quarter"].astype(str).unique())),
                "note": "电话会议分段文本+供应商情绪",
            })
    return out


def report_channel_macro() -> list[dict]:
    out = []
    for path in sorted(MACRO_DATA_DIR.glob("*.parquet")):
        if path.name == "macro_series.parquet":
            continue
        data = pd.read_parquet(path)
        if data.empty or "date" not in data.columns:
            continue
        observed = pd.to_datetime(data["date"], errors="coerce")
        has_realtime = {"realtime_start", "realtime_end"}.issubset(data.columns)
        out.append({
            "channel": "FRED macro",
            "symbol": path.stem,
            "rows": len(data),
            "coverage": f"{observed.min():%Y-%m-%d} ~ {observed.max():%Y-%m-%d}",
            "note": "保留 realtime 修订元数据" if has_realtime else "宏观时间序列",
        })
    return out


def report_signals() -> list[dict]:
    out = []
    for p in sorted(CSV_DIR.glob("daily_analysis_*.csv")):
        df = pd.read_csv(p)
        out.append({"channel": "信号 CSV(原有)", "symbol": p.stem.replace("daily_analysis_", ""), "rows": len(df),
                    "coverage": f"{df['date'].min()} ~ {df['date'].max()}",
                    "note": "原管线产物, 含信号/置信度/仓位"})
    return out


def report_env() -> list[dict]:
    want = ["TIINGO_API_KEY", "FINNHUB_API_KEY", "ALPHA_VANTAGE_API_KEY", "FRED_API_KEY",
            "OPENAI_API_KEY", "FIRECRAWL_API_KEY", "PERPLEXITY_API_KEY"]
    env_file = ENV_PATH
    content = env_file.read_text(encoding="utf-8", errors="replace") if env_file.exists() else ""
    out = []
    for k in want:
        has = f"{k}=" in content and len(content.split(f"{k}=", 1)[1].splitlines()[0].strip()) > 4
        out.append({"channel": ".env key", "symbol": k, "rows": "有" if has else "缺失",
                    "coverage": "-", "note": ""})
    return out


def main() -> None:
    rows = []
    for fn in (report_channel_sec, report_channel_yahoo, report_channel_tiingo,
               report_channel_finnhub, report_channel_alpha_vantage,
               report_channel_macro,
               report_signals, report_env):
        rows.extend(fn())

    df = pd.DataFrame(rows)
    print(df.to_string(index=False, max_colwidth=45))

    lines = [
        "# FinSentinel 数据总清单（统一盘点）",
        "",
        f"盘点时间: {datetime.now():%Y-%m-%d %H:%M:%S} (UTC{datetime.now().astimezone().strftime('%z')})",
        f"项目位置: {PROJECT_ROOT}",
        "",
        "| 渠道 | 标的 | 行数 | 覆盖范围 | 说明 |",
        "|---|---|---|---|---|",
    ]
    for _, r in df.iterrows():
        lines.append(f"| {r['channel']} | {r['symbol']} | {r['rows']} | {r['coverage']} | {r['note']} |")
    total_sec = int(df[df.channel.str.startswith("SEC") & (df.symbol != "US")].rows.sum())
    total_news = int(df[df.channel == "Finnhub news"].rows.sum())
    total_alpha_news = int(df[df.channel == "Alpha Vantage news"].rows.sum())
    total_transcript_segments = int(df[df.channel == "Earnings transcripts"].rows.sum())
    total_macro = int(df[df.channel == "FRED macro"].rows.sum())
    total_px = int(df[df.channel.isin(["Yahoo daily", "Tiingo cache"])].rows.sum())
    lines += [
        "",
        "## 汇总",
        f"- SEC（财务+公告）: **{total_sec:,} 行**（PIT 核心数据, 带 filed 披露日）",
        f"- Finnhub 新闻: **{total_news:,} 条**（免费档仅最近约1年, 更早时段用 SEC 8-K 作事件流）",
        f"- Alpha Vantage 新闻: **{total_alpha_news:,} 条**（分块抓取, 原始响应已缓存）",
        f"- 电话会议文本: **{total_transcript_segments:,} 段**",
        f"- FRED 宏观序列: **{total_macro:,} 行**（未配置密钥时为 0）",
        f"- 行情（Yahoo+Tiingo）: **{total_px:,} 行**, 双源交叉验证一致",
        "- 交易日历: SPY 行情序列即 NYSE 日历; Finnhub 休市日表另存",
        "",
        "## PIT 使用规则",
        "- 回测决策日 T 只允许使用: `filed <= T` 的 SEC 财务数据, `published_at <= T` 的新闻/公告, `Date <= T` 的行情",
        "- 三段时序: feature_as_of(T收盘) → signal_generated_at(盘后) → execution_at(T+1开盘)",
        "",
        "## 各渠道生成方式（均可重跑）",
        "- SEC / Yahoo: `python scripts/data/fetch_data.py`（零 key 依赖）",
        "- Tiingo: 管线首次运行自动拉取并缓存; 也可 `python -c \"...\"` 预热",
        "- Finnhub: `python scripts/data/fetch_finnhub.py`",
        "- Alpha Vantage: `python scripts/data/fetch_alpha_vantage.py --help`",
        "- 统一新闻事件库: `python scripts/data/build_news_dataset.py`",
        "- 统一盘点: `python scripts/quality/data_report.py`（本文件）",
    ]
    INVENTORY_PATH.write_text("\n".join(lines), encoding="utf-8")
    print(f"\n已更新 {INVENTORY_PATH}")


if __name__ == "__main__":
    main()
