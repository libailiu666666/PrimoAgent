"""Verify fetched SEC and market data, returning a CI-friendly exit code."""
import sys, warnings
from pathlib import Path
import pandas as pd

warnings.filterwarnings("ignore")
sys.stdout.reconfigure(encoding="utf-8")
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.config.paths import DATA_DIR

DATA = DATA_DIR
failures: list[str] = []

print("=" * 70)
print("1) SEC facts: PIT 语义演示 —— AAPL 季度营收，按『披露日』排列")
print("=" * 70)
f = pd.read_parquet(DATA / "sec/AAPL_facts.parquet")
required_fact_columns = {"concept", "end", "filed", "val", "form"}
missing_fact_columns = required_fact_columns - set(f.columns)
if missing_fact_columns:
    failures.append(f"AAPL facts missing columns: {sorted(missing_fact_columns)}")
concept = "RevenueFromContractWithCustomerExcludingAssessedTax"
if concept not in set(f.concept):  # pre-2018 filers use a different name
    concept = f.concept.value_counts().idxmax()
rev = f[f.concept == concept].copy()
rev["end"] = pd.to_datetime(rev["end"]); rev["filed"] = pd.to_datetime(rev["filed"])
rev = rev.sort_values(["end", "filed"]).drop_duplicates(subset=["end"], keep="last")
print(rev[["end", "val", "form", "filed"]].tail(5).to_string(index=False))
print(f"\nAAPL 全部 facts: {len(f):,} 行 | concepts: {f.concept.nunique()} | 披露日范围: {f.filed.min()} ~ {f.filed.max()}")
# PIT 规则演示：2026-03-15 决策日可用的最新季度营收
T = pd.Timestamp("2026-03-15")
pit = rev[rev.filed <= T].sort_values("filed").iloc[-1]
print(f"PIT 演示: 决策日 {T.date()} 只允许看到 end={pit.end.date()} filed={pit.filed.date()} 的营收 = ${pit.val:,.0f}")

print()
print("=" * 70)
print("2) SEC submissions: 8-K 事件流")
print("=" * 70)
for sym in ["AAPL", "TSLA"]:
    s = pd.read_parquet(DATA / f"sec/{sym}_submissions.parquet")
    s["acceptance_datetime"] = pd.to_datetime(s["acceptance_datetime"], errors="coerce")
    k8 = s[s.form == "8-K"]
    if s["acceptance_datetime"].isna().any():
        failures.append(f"{sym} submissions contain invalid acceptance_datetime")
    print(f"{sym}: filings 总数 {len(s):,}, 其中 8-K {len(k8)} 条, 最新一条接受时间: {k8.acceptance_datetime.max()}")

print()
print("=" * 70)
print("3) 行情数据质量")
print("=" * 70)
frames = {}
for p in sorted((DATA / "yahoo").glob("*_daily.parquet")):
    df = pd.read_parquet(p)
    df["Date"] = pd.to_datetime(df["Date"])
    frames[p.stem.replace("_daily", "")] = df
    wknd = (df.Date.dt.weekday >= 5).sum()
    missing_close = int(df.Close.isna().sum())
    duplicate_dates = int(df.Date.duplicated().sum())
    symbol = p.stem.replace("_daily", "")
    if wknd:
        failures.append(f"{symbol}: weekend rows={wknd}")
    if missing_close:
        failures.append(f"{symbol}: missing Close={missing_close}")
    if duplicate_dates:
        failures.append(f"{symbol}: duplicate dates={duplicate_dates}")
    print(f"{symbol:5s} rows={len(df)} range={df.Date.min():%Y-%m-%d}~{df.Date.max():%Y-%m-%d} 周末行={wknd} NaN收盘={missing_close} 重复日期={duplicate_dates}")

# 日历一致性: 各股票日期并集应与 SPY 一致（美股同一交易所日历）
spy_dates = set(frames["SPY"].Date)
for sym, df in frames.items():
    extra = set(df.Date) - spy_dates
    if extra and sym != "VIX":
        print(f"[日历] {sym} 有 {len(extra)} 个 SPY 没有的日期: {sorted(extra)[:5]}")
        failures.append(f"{sym}: {len(extra)} dates outside SPY calendar")
missing = spy_dates - set(frames["AAPL"].Date)
print(f"SPY 有而 AAPL 没有的日期（停牌日等）: {sorted(missing)[:5] if missing else '无'}")
print(f"交易日历: SPY 序列即 NYSE 日历, {len(spy_dates)} 个交易日 ({min(spy_dates):%Y-%m-%d} ~ {max(spy_dates):%Y-%m-%d})")

print()
print("=" * 70)
print("4) 股价 vs SEC 财报时间线对齐检查 (AAPL 2026)")
print("=" * 70)
aapl_px = frames["AAPL"][frames["AAPL"].Date >= "2026-01-01"]
q = rev[(rev.end >= "2026-01-01")]
print(f"AAPL 2026 年价格: {len(aapl_px)} 个交易日, 最新收盘 {aapl_px.iloc[-1].Close:.2f} ({aapl_px.iloc[-1].Date:%Y-%m-%d})")
for _, r in q.iterrows():
    print(f"  财报期结束 {r.end.date()} -> 披露于 {r.filed.date()} (${r.val:,.0f})")
vix = frames["VIX"]
print(f"VIX 最新: {vix.iloc[-1].Close:.2f} ({vix.iloc[-1].Date:%Y-%m-%d}) | 10年范围 {vix.Close.min():.1f} ~ {vix.Close.max():.1f}")

print()
print("=" * 70)
if failures:
    print(f"QUALITY GATE: FAIL ({len(failures)} 项)")
    for failure in failures:
        print(f"- {failure}")
    raise SystemExit(1)
print("QUALITY GATE: PASS")
