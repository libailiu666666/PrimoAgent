"""AI安全黄金数据集与事件研究结果加载器。

严格遵循 PIT（Point-in-Time）原则：
- 仅读取当时可用特征 ``gold_features.json`` 及冻结事件研究结果 ``event_level_results.csv``；
- 市场状态 ``regime_daily.csv`` 仅查询严格早于 ``analysis_date`` 的最近交易日收盘状态；
- 不以任何未来股价反推历史风险等级。
"""
from __future__ import annotations

import csv
import json
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .config import COMPANY_PROFILES, resolve_data_dir, resolve_regime_file
from .schemas import HistoricalEventRecord, clean_float, normalize_date_str


def _parse_bool(val: Any) -> bool:
    if isinstance(val, bool):
        return val
    return str(val).strip().lower() in ("true", "1", "yes")


def _infer_industry(ticker: str, autonomous_driving: bool) -> Tuple[str, str]:
    profile = COMPANY_PROFILES.get(ticker.upper())
    if profile:
        return str(profile["sector"]), str(profile["subsector"])
    if autonomous_driving:
        return "automotive_ai", "autonomous_vehicles"
    return "unknown", "unknown"


@lru_cache(maxsize=8)
def load_historical_events(data_dir: Optional[str] = None) -> Tuple[HistoricalEventRecord, ...]:
    """加载并合并 31 条黄金事件特征与事件研究结果。

    返回按 ``known_at`` 升序排列的只读元组。若数据目录不存在则返回空元组。
    """
    base = resolve_data_dir(Path(data_dir) if data_dir else None)
    features_path = base / "gold" / "gold_features.json"
    results_csv = base / "event_study" / "stage2_v1" / "event_level_results.csv"

    if not results_csv.exists():
        return ()

    features_by_id: Dict[str, Dict[str, Any]] = {}
    if features_path.exists():
        raw_features = json.loads(features_path.read_text(encoding="utf-8"))
        for item in raw_features:
            features_by_id[str(item["event_id"])] = item

    records: List[HistoricalEventRecord] = []
    with results_csv.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            event_id = str(row["event_id"]).strip()
            feat = features_by_id.get(event_id, {})
            ticker = str(row["ticker"]).strip().upper()
            auto_flag = _parse_bool(row.get("autonomous_driving", False))
            sector, subsector = _infer_industry(ticker, auto_flag)
            regime_raw = (row.get("regime") or "").strip()
            regime = regime_raw if regime_raw in ("Bull", "Neutral", "Bear") else None

            cand_num_raw = row.get("source_candidate_number")
            cand_num = int(cand_num_raw) if cand_num_raw and str(cand_num_raw).isdigit() else None

            records.append(
                HistoricalEventRecord(
                    event_id=event_id,
                    source_candidate_number=cand_num,
                    ticker=ticker,
                    company=str(row.get("company") or feat.get("affected_company") or ticker),
                    title=str(row.get("title") or feat.get("title") or ""),
                    asof_facts=str(feat.get("asof_facts") or ""),
                    known_at=normalize_date_str(row.get("known_at")) or "",
                    t0=normalize_date_str(row.get("T0")) or "",
                    event_status=str(row.get("event_status") or feat.get("event_status") or "uncertain").lower(),
                    event_type=str(row.get("event_type") or feat.get("event_type") or "other_ai_safety_risk").lower(),
                    severity=str(row.get("severity") or feat.get("severity") or "unknown").lower(),
                    autonomous_driving=auto_flag,
                    sector=sector,
                    subsector=subsector,
                    regime=regime,
                    source_url=(row.get("source_url") or "").strip() or None,
                    car_01=clean_float(row.get("car_01")),
                    event_end_01=normalize_date_str(row.get("event_end_01")),
                    car_05=clean_float(row.get("car_05")),
                    vol_change_05_pp=clean_float(row.get("vol_change_05_pp")),
                    mdd_05=clean_float(row.get("mdd_05")),
                    event_end_05=normalize_date_str(row.get("event_end_05")),
                    car_020=clean_float(row.get("car_020")),
                    vol_change_020_pp=clean_float(row.get("vol_change_020_pp")),
                    mdd_020=clean_float(row.get("mdd_020")),
                    event_end_020=normalize_date_str(row.get("event_end_020")),
                    overlapping_event_window_count=int(row.get("overlapping_event_window_count") or 0),
                    same_company_event_count=int(row.get("same_company_event_count") or 0),
                )
            )

    records.sort(key=lambda r: (r.known_at, r.t0, r.event_id))
    return tuple(records)


def load_case_studies(data_dir: Optional[str] = None) -> List[Dict[str, Any]]:
    """加载 6 个事前选定的深度案例分析结果。"""
    base = resolve_data_dir(Path(data_dir) if data_dir else None)
    path = base / "event_study" / "stage2_v1" / "case_study_results.json"
    if not path.exists():
        return []
    return json.loads(path.read_text(encoding="utf-8"))


def load_candidate_reviews(data_dir: Optional[str] = None) -> List[Dict[str, Any]]:
    """加载 Stage 1 的 109 条候选审阅记录（用于实验一的负例与未决样本构造）。"""
    base = resolve_data_dir(Path(data_dir) if data_dir else None)
    path = base / "gold" / "candidate_reviews.json"
    if not path.exists():
        return []
    return json.loads(path.read_text(encoding="utf-8"))


def load_summary_statistics(data_dir: Optional[str] = None) -> List[Dict[str, Any]]:
    """加载冻结的分组汇总统计表 ``summary_statistics.csv``。"""
    base = resolve_data_dir(Path(data_dir) if data_dir else None)
    path = base / "event_study" / "stage2_v1" / "summary_statistics.csv"
    if not path.exists():
        return []
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


@lru_cache(maxsize=4)
def _load_regime_series(regime_path_str: str) -> Tuple[Tuple[str, str], ...]:
    """读取并缓存 (date, regime) 升序序列。"""
    path = Path(regime_path_str)
    if not path.exists():
        return ()
    rows: List[Tuple[str, str]] = []
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            d = normalize_date_str(row.get("date"))
            r = (row.get("regime") or "").strip()
            if d and r in ("Bull", "Neutral", "Bear"):
                rows.append((d, r))
    rows.sort(key=lambda x: x[0])
    return tuple(rows)


def lookup_pit_regime(
    analysis_date: str,
    regime_file: Optional[Path] = None,
) -> Tuple[Optional[str], Optional[str]]:
    """按严格 PIT 口径查询 ``analysis_date`` 之前最近一个交易日的市场状态。

    严格要求 ``regime_date < analysis_date``，绝不读取分析当日收盘状态。
    返回 ``(regime, regime_asof_date)``；未覆盖时返回 ``(None, None)``。
    """
    norm_date = normalize_date_str(analysis_date)
    if norm_date is None:
        return None, None
    resolved = resolve_regime_file(regime_file)
    if resolved is None:
        return None, None

    series = _load_regime_series(str(resolved))
    if not series:
        return None, None

    # 二分查找严格小于 norm_date 的最大日期
    lo, hi = 0, len(series) - 1
    best_idx = -1
    while lo <= hi:
        mid = (lo + hi) // 2
        if series[mid][0] < norm_date:
            best_idx = mid
            lo = mid + 1
        else:
            hi = mid - 1

    if best_idx == -1:
        return None, None
    # 若最近日期与分析日期相距超过 14 个自然日（例如 2022 之前或远期日期），视为未覆盖
    from datetime import date as _date

    delta_days = (_date.fromisoformat(norm_date) - _date.fromisoformat(series[best_idx][0])).days
    if delta_days > 14:
        return None, None
    return series[best_idx][1], series[best_idx][0]
