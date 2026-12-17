"""PIT 历史数据统一访问层（复用 src/data/historical_store.py 与本地冻结 parquet/CSV）。

所有历史查询强制执行 Point-in-Time 时间边界：
  - 行情：bar 收盘可见时刻 close_time_utc(T) <= feature_as_of
  - 新闻：available_at <= feature_as_of（绝不使用 published_at 或未来记录）
  - 历史旧五智能体 CSV：严格按 date == analysis_date 匹配，不读取未来行
"""
from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

import pandas as pd

from src.config.paths import (
    CSV_OUTPUT_DIR,
    NEWS_DATA_DIR,
    PROJECT_ROOT,
    TIINGO_CACHE_DIR,
)
from src.data.contracts import DEFAULT_EXCHANGE, close_time_utc, ensure_utc
from src.data.historical_store import HistoricalDataStore

NEWS_PRIMARY_FILE = NEWS_DATA_DIR / "news_events_primary.parquet"


class HistoricalDataProvider:
    """只读本地历史数据提供器，带缓存但每次查询均严格执行 PIT 截断。"""

    def __init__(
        self,
        *,
        tiingo_dir: Optional[Path] = None,
        news_file: Optional[Path] = None,
        legacy_csv_dir: Optional[Path] = None,
        enable_network_guard: bool = True,
    ) -> None:
        self.tiingo_dir = Path(tiingo_dir) if tiingo_dir else TIINGO_CACHE_DIR
        self.news_file = Path(news_file) if news_file else NEWS_PRIMARY_FILE
        self.legacy_csv_dir = Path(legacy_csv_dir) if legacy_csv_dir else CSV_OUTPUT_DIR
        self._store = HistoricalDataStore(mode="historical" if enable_network_guard else "live")
        self._ohlcv_cache: Dict[str, pd.DataFrame] = {}
        self._news_cache: Optional[pd.DataFrame] = None
        self._legacy_csv_cache: Dict[str, pd.DataFrame] = {}

    # ------------------------------------------------------------------ 股票与日期查询

    def list_available_symbols(self) -> List[str]:
        """返回本地拥有真实 OHLCV 历史行情的股票代码列表（升序）。"""
        if not self.tiingo_dir.exists():
            return []
        symbols = []
        for path in sorted(self.tiingo_dir.glob("*_ohlcv.parquet")):
            stem = path.stem
            if stem.endswith("_ohlcv"):
                symbols.append(stem[:-6].upper())
        return sorted(set(symbols))

    def list_legacy_decision_symbols(self) -> List[str]:
        """返回拥有原始五智能体历史决策 CSV 记录的股票列表。"""
        if not self.legacy_csv_dir.exists():
            return []
        symbols = []
        for path in sorted(self.legacy_csv_dir.glob("daily_analysis_*.csv")):
            sym = path.stem.replace("daily_analysis_", "").upper()
            if sym:
                symbols.append(sym)
        return sorted(set(symbols))

    def _load_ohlcv_full(self, symbol: str) -> pd.DataFrame:
        sym = symbol.upper()
        if sym in self._ohlcv_cache:
            return self._ohlcv_cache[sym]

        path = self.tiingo_dir / f"{sym}_ohlcv.parquet"
        if not path.exists():
            return pd.DataFrame()

        df = pd.read_parquet(path)
        if df.empty:
            self._ohlcv_cache[sym] = df
            return df

        df = df.copy()
        df["date"] = pd.to_datetime(df["date"], errors="coerce").dt.tz_localize(None)
        df = df.dropna(subset=["date"]).sort_values("date").reset_index(drop=True)
        df["date_str"] = df["date"].dt.strftime("%Y-%m-%d")
        df["known_at"] = df["date"].map(lambda d: close_time_utc(d, DEFAULT_EXCHANGE))
        self._ohlcv_cache[sym] = df
        return df

    def list_available_dates(
        self,
        symbol: str,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
    ) -> List[str]:
        """返回指定股票在区间内的可用交易日列表（YYYY-MM-DD）。"""
        df = self._load_ohlcv_full(symbol)
        if df.empty:
            return []
        mask = pd.Series(True, index=df.index)
        if start_date:
            mask &= df["date_str"] >= start_date
        if end_date:
            mask &= df["date_str"] <= end_date
        return df.loc[mask, "date_str"].tolist()

    # ------------------------------------------------------------------ PIT 行情

    def get_feature_as_of(self, analysis_date: str) -> pd.Timestamp:
        """返回指定交易日的美股常规收盘 UTC 时点（作为 PIT 特征截止时间）。"""
        return ensure_utc(close_time_utc(pd.Timestamp(analysis_date), DEFAULT_EXCHANGE))

    def get_ohlcv_window(
        self,
        symbol: str,
        analysis_date: str,
        lookback_days: int = 120,
        require_exact_date: bool = True,
    ) -> Dict[str, Any]:
        """严格按 PIT 截断获取截至 analysis_date 的历史 OHLCV 窗口。

        不会包含任何 analysis_date 之后的未来行情。
        """
        sym = symbol.upper()
        feature_as_of = self.get_feature_as_of(analysis_date)
        full_df = self._load_ohlcv_full(sym)

        if full_df.empty:
            return {
                "available": False,
                "reason": f"本地未找到股票 {sym} 的历史行情数据",
                "symbol": sym,
                "analysis_date": analysis_date,
                "feature_as_of": feature_as_of.isoformat(),
                "source": f"output/cache/tiingo/{sym}_ohlcv.parquet",
                "df": pd.DataFrame(),
                "bar": None,
            }

        # PIT 严格过滤：仅允许 known_at <= feature_as_of
        pit_df = full_df[full_df["known_at"] <= feature_as_of].copy()
        if pit_df.empty:
            return {
                "available": False,
                "reason": f"{sym} 在 {analysis_date} 及之前无可用历史行情（最早日期 {full_df['date_str'].iloc[0]}）",
                "symbol": sym,
                "analysis_date": analysis_date,
                "feature_as_of": feature_as_of.isoformat(),
                "source": f"output/cache/tiingo/{sym}_ohlcv.parquet",
                "df": pd.DataFrame(),
                "bar": None,
            }

        has_exact = bool((pit_df["date_str"] == analysis_date).any())
        if require_exact_date and not has_exact:
            last_date = pit_df["date_str"].iloc[-1]
            return {
                "available": False,
                "reason": (
                    f"{sym} 在 {analysis_date} 无交易日行情（可能为非交易日或超出范围；"
                    f"截至该日最近可用交易日为 {last_date}）"
                ),
                "symbol": sym,
                "analysis_date": analysis_date,
                "feature_as_of": feature_as_of.isoformat(),
                "source": f"output/cache/tiingo/{sym}_ohlcv.parquet",
                "df": pd.DataFrame(),
                "bar": None,
            }

        if lookback_days is not None and lookback_days > 0:
            cutoff = pd.Timestamp(analysis_date) - timedelta(days=lookback_days)
            window_df = pit_df[pit_df["date"] >= cutoff].reset_index(drop=True)
        else:
            window_df = pit_df.reset_index(drop=True)

        # 防未来数据泄露双重断言
        assert (window_df["date_str"] <= analysis_date).all(), "PIT violation in OHLCV window!"
        assert (window_df["known_at"] <= feature_as_of).all(), "PIT timestamp violation!"

        last_row = window_df.iloc[-1]
        split_factor = float(last_row["splitFactor"]) if "splitFactor" in last_row and pd.notna(last_row["splitFactor"]) else 1.0
        div_cash = float(last_row["divCash"]) if "divCash" in last_row and pd.notna(last_row["divCash"]) else 0.0
        bar = {
            "date": str(last_row["date_str"]),
            "open": float(last_row["open"]),
            "high": float(last_row["high"]),
            "low": float(last_row["low"]),
            "close": float(last_row["close"]),
            "volume": int(last_row["volume"]),
            "split_factor": split_factor,
            "div_cash": div_cash,
            "adj_open": float(last_row["adjOpen"]) if "adjOpen" in last_row else float(last_row["open"]),
            "adj_close": float(last_row["adjClose"]) if "adjClose" in last_row else float(last_row["close"]),
        }

        return {
            "available": True,
            "reason": "",
            "symbol": sym,
            "analysis_date": analysis_date,
            "feature_as_of": feature_as_of.isoformat(),
            "source": f"output/cache/tiingo/{sym}_ohlcv.parquet",
            "n_bars": int(len(window_df)),
            "window_start": str(window_df["date_str"].iloc[0]),
            "window_end": str(window_df["date_str"].iloc[-1]),
            "bar": bar,
            "df": window_df,
        }

    def get_next_trading_bar(self, symbol: str, signal_date: str) -> Optional[Dict[str, Any]]:
        """返回严格晚于 signal_date 的下一交易日行情（供回测 T+1 开盘执行）。"""
        full_df = self._load_ohlcv_full(symbol)
        if full_df.empty:
            return None
        future = full_df[full_df["date_str"] > signal_date]
        if future.empty:
            return None
        row = future.iloc[0]
        split_factor = float(row["splitFactor"]) if "splitFactor" in row and pd.notna(row["splitFactor"]) else 1.0
        div_cash = float(row["divCash"]) if "divCash" in row and pd.notna(row["divCash"]) else 0.0
        return {
            "date": str(row["date_str"]),
            "open": float(row["open"]),
            "high": float(row["high"]),
            "low": float(row["low"]),
            "close": float(row["close"]),
            "volume": int(row["volume"]),
            "split_factor": split_factor,
            "div_cash": div_cash,
            "adj_open": float(row["adjOpen"]) if "adjOpen" in row else float(row["open"]),
            "adj_close": float(row["adjClose"]) if "adjClose" in row else float(row["close"]),
        }

    @staticmethod
    def build_pit_split_adjusted_ohlcv(window_df: pd.DataFrame) -> pd.DataFrame:
        """将已按 PIT 截断的窗口 OHLCV 统一折算到窗口末日（analysis_date）的同股本口径。

        数学定义（零未来泄露、无重复复权）：
          - 仅使用窗口内已知的 splitFactor（全部来自 <= analysis_date 的真实行情行）。
          - 对任意历史行 i，其后续已发生拆股的累计乘积为：
              cum_split_after[i] = prod_{k = i+1 .. n-1} splitFactor[k]
            窗口末日（analysis_date）本身 cum_split_after[n-1] = 1.0，因此当日价格保持原始价格不变。
          - 折算公式：p_adj[i] = p_raw[i] / cum_split_after[i]，vol_adj[i] = vol_raw[i] * cum_split_after[i]。
        """
        if window_df is None or window_df.empty:
            return pd.DataFrame()

        df = window_df.copy().reset_index(drop=True)
        if "splitFactor" in df.columns:
            sf = pd.to_numeric(df["splitFactor"], errors="coerce").fillna(1.0)
        elif "split_factor" in df.columns:
            sf = pd.to_numeric(df["split_factor"], errors="coerce").fillna(1.0)
        else:
            sf = pd.Series(1.0, index=df.index, dtype=float)
        sf = sf.where(sf > 0.0, 1.0)

        # 后向累计乘积（严格不含当日自身，仅累计 (i, n-1] 区间已发生的拆股）
        rev_cum = sf.iloc[::-1].cumprod().iloc[::-1]
        cum_after = rev_cum.shift(-1).fillna(1.0)

        for col in ("open", "high", "low", "close"):
            if col in df.columns:
                df[col] = pd.to_numeric(df[col], errors="coerce") / cum_after
        if "volume" in df.columns:
            df["volume"] = pd.to_numeric(df["volume"], errors="coerce") * cum_after
        df["pit_cum_split_after"] = cum_after
        return df

    # ------------------------------------------------------------------ PIT 新闻

    def _load_news_full(self) -> pd.DataFrame:
        if self._news_cache is not None:
            return self._news_cache
        if not self.news_file.exists():
            self._news_cache = pd.DataFrame()
            return self._news_cache
        df = pd.read_parquet(self.news_file)
        if not df.empty:
            df = df.copy()
            df["ticker"] = df["ticker"].astype(str).str.upper()
            df["available_at"] = pd.to_datetime(df["available_at"], utc=True, errors="coerce")
            df = df.dropna(subset=["available_at"])
        self._news_cache = df
        return df

    def get_pit_news(
        self,
        symbol: str,
        analysis_date: str,
        lookback_days: int = 7,
        limit: int = 20,
    ) -> Dict[str, Any]:
        """获取截至 analysis_date 收盘可用（available_at <= feature_as_of）的历史新闻。"""
        sym = symbol.upper()
        feature_as_of = self.get_feature_as_of(analysis_date)
        news_df = self._load_news_full()

        if news_df.empty:
            return {
                "available": False,
                "symbol": sym,
                "analysis_date": analysis_date,
                "feature_as_of": feature_as_of.isoformat(),
                "source": "output/data/news/news_events_primary.parquet",
                "count": 0,
                "items": [],
                "reason": "本地新闻库文件不存在或为空",
            }

        mask = (news_df["ticker"] == sym) & (news_df["available_at"] <= feature_as_of)
        if lookback_days is not None and lookback_days > 0:
            lower = feature_as_of - timedelta(days=lookback_days)
            mask &= news_df["available_at"] > lower

        sub = news_df.loc[mask].sort_values("available_at", ascending=False)
        # 防未来数据泄露断言
        if not sub.empty:
            assert (sub["available_at"] <= feature_as_of).all(), "PIT news leakage detected!"

        total_count = int(len(sub))
        if limit and limit > 0:
            sub = sub.head(limit)

        items: List[Dict[str, Any]] = []
        for _, row in sub.iterrows():
            title_val = str(row.get("title", "") or "")
            summary_val = str(row.get("summary", "") or "")
            url_raw = row.get("url")
            url_val = str(url_raw).strip() if pd.notna(url_raw) and str(url_raw).strip() else None
            pub_raw = row.get("published_at")
            pub_val = str(pub_raw) if pd.notna(pub_raw) and str(pub_raw).strip() else None
            avail_iso = row["available_at"].isoformat()
            items.append(
                {
                    "id": str(row.get("id", "")),
                    "ticker": sym,
                    "provider": str(row.get("provider", "") or ""),
                    "event_kind": str(row.get("event_kind", "") or ""),
                    "title": title_val,
                    "summary": summary_val,
                    "text": summary_val if summary_val else title_val,
                    "source": str(row.get("source", "") or ""),
                    "url": url_val,
                    "published_at": pub_val,
                    "available_at": avail_iso,
                    "known_at": avail_iso,
                }
            )

        return {
            "available": True,
            "symbol": sym,
            "analysis_date": analysis_date,
            "feature_as_of": feature_as_of.isoformat(),
            "source": "output/data/news/news_events_primary.parquet",
            "lookback_days": lookback_days,
            "count": total_count,
            "returned_count": len(items),
            "items": items,
            "reason": "" if total_count > 0 else f"近 {lookback_days} 天内无可用 PIT 新闻记录",
        }

    # ------------------------------------------------------------------ 历史旧五智能体决策 CSV

    def _load_legacy_csv(self, symbol: str) -> pd.DataFrame:
        sym = symbol.upper()
        if sym in self._legacy_csv_cache:
            return self._legacy_csv_cache[sym]
        path = self.legacy_csv_dir / f"daily_analysis_{sym}.csv"
        if not path.exists():
            self._legacy_csv_cache[sym] = pd.DataFrame()
            return self._legacy_csv_cache[sym]
        df = pd.read_csv(path)
        if not df.empty and "date" in df.columns:
            df["date"] = df["date"].astype(str).str.slice(0, 10)
        self._legacy_csv_cache[sym] = df
        return df

    def get_legacy_decision_record(self, symbol: str, analysis_date: str) -> Optional[Dict[str, Any]]:
        """查找旧五智能体历史落盘 CSV 中是否存在 (symbol, analysis_date) 原始记录。"""
        sym = symbol.upper()
        df = self._load_legacy_csv(sym)
        if df.empty or "date" not in df.columns:
            return None
        matched = df[df["date"] == analysis_date]
        if matched.empty:
            return None
        row = matched.iloc[0].to_dict()
        row["_source"] = f"output/csv/daily_analysis_{sym}.csv"
        return row

    # ------------------------------------------------------------------ 数据可用性诊断

    def get_data_availability_report(self) -> Dict[str, Any]:
        """返回本地历史行情、新闻与历史决策记录的可用范围摘要。"""
        symbols = self.list_available_symbols()
        legacy_symbols = self.list_legacy_decision_symbols()
        ohlcv_summary = {}
        for sym in symbols[:5]:
            dates = self.list_available_dates(sym)
            if dates:
                ohlcv_summary[sym] = {"count": len(dates), "start": dates[0], "end": dates[-1]}
        if "MSFT" in symbols and "MSFT" not in ohlcv_summary:
            dates = self.list_available_dates("MSFT")
            if dates:
                ohlcv_summary["MSFT"] = {"count": len(dates), "start": dates[0], "end": dates[-1]}

        news_df = self._load_news_full()
        news_summary = {
            "exists": self.news_file.exists(),
            "rows": int(len(news_df)),
            "tickers": int(news_df["ticker"].nunique()) if not news_df.empty else 0,
            "min_available_at": news_df["available_at"].min().isoformat() if not news_df.empty else None,
            "max_available_at": news_df["available_at"].max().isoformat() if not news_df.empty else None,
        }

        legacy_summary = {}
        for sym in legacy_symbols:
            df = self._load_legacy_csv(sym)
            if not df.empty:
                legacy_summary[sym] = {
                    "rows": int(len(df)),
                    "start": str(df["date"].min()),
                    "end": str(df["date"].max()),
                }

        return {
            "repo_root": str(PROJECT_ROOT),
            "ohlcv_symbols_count": len(symbols),
            "ohlcv_symbols": symbols,
            "ohlcv_sample_ranges": ohlcv_summary,
            "pit_news": news_summary,
            "legacy_5agent_csv": legacy_summary,
        }
