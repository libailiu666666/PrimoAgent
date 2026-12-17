"""任务4：金融市场影响分析与探索性预测模块。

基于已冻结事件研究数据，对当前 AI 安全事件可能产生的金融市场影响进行历史经验统计
与受控探索性评估：
- 优先输出短期 2 个交易日窗口 [0,+1] 的累计异常收益率均值 (CAR) 与负异常收益比例；
- 同步输出 6 个交易日 [0,+5] 与 21 个交易日 [0,+20] 窗口的 CAR、负异常收益比例、
  年化波动率变化（小数口径）与最大回撤（小数口径）；
- 严格执行 PIT 窗口成熟边界（``event_end < analysis_date``）与自身排除；
- 当有效相似样本少于 3 条时，输出样本不足（相关数值为 None/null）并保留相似案例展示；
- 明确区分“历史经验统计”、“探索性预测”与“实际市场表现”，禁止将 31 条小样本
  包装为已验证的稳定市场预测模型；
- 内置按时间顺序拟合的探索性逻辑回归基线（可选输出，受最小成熟样本与类别平衡约束）。
"""
from __future__ import annotations

from statistics import mean, median
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
from sklearn.linear_model import LogisticRegression

from .config import (
    COMPANY_PROFILES,
    EVENT_TYPES,
    MIN_VALID_SIMILAR_SAMPLES,
    SEVERITY_ORDINAL,
    SUPPORTED_WINDOWS,
    WINDOW_TRADING_DAYS,
)
from .schemas import HistoricalEventRecord, clean_float, normalize_date_str


def _classify_direction(
    avg_car: Optional[float],
    downside_prob: Optional[float],
    sample_count: int,
    min_samples: int,
) -> str:
    """判定潜在影响方向：negative（偏负面）/ positive（偏正面）/ uncertain（不确定）。"""
    if sample_count < min_samples or avg_car is None or downside_prob is None:
        return "uncertain"
    if avg_car <= -0.005 and downside_prob >= 0.55:
        return "negative"
    if avg_car >= 0.005 and downside_prob <= 0.45:
        return "positive"
    return "uncertain"


def _compute_single_window_stats(
    matched_records: Sequence[HistoricalEventRecord],
    *,
    analysis_date: str,
    window: str,
    min_samples: int = MIN_VALID_SIMILAR_SAMPLES,
) -> Dict[str, Any]:
    """计算单个观察窗口的严格 PIT 历史经验统计指标。"""
    norm_date = normalize_date_str(analysis_date) or ""
    trading_days = WINDOW_TRADING_DAYS.get(window, 2)

    cars: List[float] = []
    vol_changes: List[float] = []
    mdds: List[float] = []
    matured_ids: List[str] = []

    for rec in matched_records:
        if window == "01":
            end_d = rec.event_end_01
            car_v = rec.car_01
            vol_pp = None
            mdd_v = None
        elif window == "05":
            end_d = rec.event_end_05
            car_v = rec.car_05
            vol_pp = rec.vol_change_05_pp
            mdd_v = rec.mdd_05
        else:
            end_d = rec.event_end_020
            car_v = rec.car_020
            vol_pp = rec.vol_change_020_pp
            mdd_v = rec.mdd_020

        # 严格 PIT：只有观察窗口在 analysis_date 之前完全结束的事件才可纳入统计
        if not end_d or end_d >= norm_date:
            continue
        if car_v is None:
            continue

        matured_ids.append(rec.event_id)
        cars.append(float(car_v))
        if vol_pp is not None:
            # 统一换算为小数口径（百分点 / 100），例如 +4.77 pp -> +0.0477
            vol_changes.append(float(vol_pp) / 100.0)
        if mdd_v is not None:
            mdds.append(float(mdd_v))

    n = len(cars)
    sufficient = n >= min_samples

    if not sufficient:
        return {
            "window": f"[0,+{trading_days - 1}]",
            "window_code": window,
            "trading_days": trading_days,
            "metric_nature": "historical_empirical_statistics",
            "sample_count": n,
            "sufficient_sample": False,
            "expected_car": None,
            "median_car": None,
            "downside_probability": None,
            "volatility_change": None,
            "max_drawdown": None,
            "impact_direction": "uncertain",
            "matured_event_ids": matured_ids,
            "note": f"有效相似历史样本不足（N={n} < {min_samples}），不输出汇总估计值。",
        }

    avg_car = clean_float(mean(cars))
    med_car = clean_float(median(cars))
    neg_prob = clean_float(sum(1 for c in cars if c < 0.0) / n)
    avg_vol_chg = clean_float(mean(vol_changes)) if len(vol_changes) >= min_samples else None
    avg_mdd = clean_float(mean(mdds)) if len(mdds) >= min_samples else None
    direction = _classify_direction(avg_car, neg_prob, n, min_samples)

    return {
        "window": f"[0,+{trading_days - 1}]",
        "window_code": window,
        "trading_days": trading_days,
        "metric_nature": "historical_empirical_statistics",
        "sample_count": n,
        "sufficient_sample": True,
        "expected_car": avg_car,
        "median_car": med_car,
        "downside_probability": neg_prob,
        "volatility_change": avg_vol_chg,
        "max_drawdown": avg_mdd,
        "impact_direction": direction,
        "matured_event_ids": matured_ids,
        "note": (
            f"基于 {n} 条已成熟历史相似事件的经验统计（窗口 [0,+{trading_days - 1}]）；"
            "属于历史经验分布参考，不构成因果或确定性市场预测。"
        ),
    }


def _encode_event_features(
    *,
    event_status: Optional[str],
    severity: Optional[str],
    event_type: Optional[str],
    autonomous_driving: bool,
) -> List[float]:
    """构造仅依赖当时可得信息的低维探索性特征向量（绝不含未来行情）。"""
    is_incident = 1.0 if event_status == "incident" else 0.0
    sev_ord = float(SEVERITY_ORDINAL.get((severity or "").lower(), 2)) / 4.0
    is_safety_crit = 1.0 if event_type == "safety_critical_ai_failure" else 0.0
    is_privacy = 1.0 if event_type == "privacy_data_leakage" else 0.0
    is_auto = 1.0 if autonomous_driving else 0.0
    return [is_incident, sev_ord, is_safety_crit, is_privacy, is_auto]


def fit_exploratory_downside_model(
    all_historical_events: Sequence[HistoricalEventRecord],
    *,
    analysis_date: str,
    query_symbol: str,
    query_event_type: Optional[str],
    query_event_status: Optional[str],
    query_severity: Optional[str],
    window: str = "01",
    min_train_samples: int = 10,
    exclude_event_ids: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """按严格时间顺序拟合的探索性逻辑回归基线模型。

    仅使用 ``analysis_date`` 之前已成熟的历史事件作为训练集，预测 ``CAR < 0`` 的探索性概率。
    明确标注 ``exploratory_only=True``，绝不冒充已验证的稳定预测模型。
    """
    norm_date = normalize_date_str(analysis_date) or ""
    exclude_set = set(exclude_event_ids or ())

    x_rows: List[List[float]] = []
    y_rows: List[int] = []

    for rec in all_historical_events:
        if rec.event_id in exclude_set:
            continue
        end_d = rec.event_end_01 if window == "01" else (rec.event_end_05 if window == "05" else rec.event_end_020)
        car_v = rec.car_01 if window == "01" else (rec.car_05 if window == "05" else rec.car_020)
        if not rec.known_at or rec.known_at >= norm_date:
            continue
        if not end_d or end_d >= norm_date:
            continue
        if car_v is None:
            continue
        x_rows.append(
            _encode_event_features(
                event_status=rec.event_status,
                severity=rec.severity,
                event_type=rec.event_type,
                autonomous_driving=rec.autonomous_driving,
            )
        )
        y_rows.append(1 if car_v < 0.0 else 0)

    n_train = len(y_rows)
    if n_train < min_train_samples or len(set(y_rows)) < 2:
        return {
            "exploratory_only": True,
            "available": False,
            "model": "logistic_regression_l2_pit",
            "target": f"car_{window} < 0",
            "train_sample_count": n_train,
            "predicted_downside_probability": None,
            "caveat": (
                f"历史已成熟训练样本不足（N={n_train} < {min_train_samples} 或标签类别单一），"
                "暂不输出探索性回归预测。"
            ),
        }

    x_arr = np.asarray(x_rows, dtype=float)
    y_arr = np.asarray(y_rows, dtype=int)

    clf = LogisticRegression(C=0.5, max_iter=500, random_state=42)
    clf.fit(x_arr, y_arr)

    profile = COMPANY_PROFILES.get(query_symbol.upper(), {})
    q_auto = bool(profile.get("autonomous_driving", False))
    q_vec = np.asarray(
        [
            _encode_event_features(
                event_status=query_event_status,
                severity=query_severity,
                event_type=query_event_type,
                autonomous_driving=q_auto,
            )
        ],
        dtype=float,
    )
    prob = float(clf.predict_proba(q_vec)[0, 1])

    return {
        "exploratory_only": True,
        "available": True,
        "model": "logistic_regression_l2_pit",
        "target": f"car_{window} < 0",
        "train_sample_count": n_train,
        "train_positive_rate": clean_float(float(y_arr.mean())),
        "predicted_downside_probability": clean_float(prob),
        "features": [
            "is_incident",
            "severity_ordinal",
            "is_safety_critical_ai_failure",
            "is_privacy_data_leakage",
            "is_autonomous_driving",
        ],
        "caveat": (
            "本结果仅为按时间顺序拟合的探索性逻辑回归基线输出；当前总事件集仅 31 条，"
            "样本量不足以验证稳定市场预测能力，仅供研究对照，不得等同于可靠收益预测。"
        ),
    }


def evaluate_market_impact(
    matched_records: Sequence[HistoricalEventRecord],
    *,
    all_historical_events: Sequence[HistoricalEventRecord],
    analysis_date: str,
    symbol: str,
    event_type: Optional[str],
    event_status: Optional[str],
    severity: Optional[str],
    primary_window: str = "01",
    min_samples: int = MIN_VALID_SIMILAR_SAMPLES,
    enable_exploratory_model: bool = True,
    exclude_event_ids: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """综合计算多窗口历史市场影响统计，并生成顶层汇总指标与探索性基线结果。"""
    window_metrics: Dict[str, Dict[str, Any]] = {}
    for w in SUPPORTED_WINDOWS:
        window_metrics[f"window_{w}"] = _compute_single_window_stats(
            matched_records,
            analysis_date=analysis_date,
            window=w,
            min_samples=min_samples,
        )

    primary_key = f"window_{primary_window}" if f"window_{primary_window}" in window_metrics else "window_01"
    primary = window_metrics[primary_key]
    w05 = window_metrics["window_05"]

    # 顶层 CAR 与负异常收益比例采用主窗口（默认短期 2 个交易日 [0,+1]）
    sample_count = int(primary["sample_count"])
    expected_car = primary["expected_car"]
    downside_probability = primary["downside_probability"]
    impact_direction = primary["impact_direction"]

    # 波动率变化与最大回撤在 [0,+1] 2日窗口无定义，优先取已成熟的最短风险窗口 [0,+5]
    if primary_window == "01":
        volatility_change = w05["volatility_change"] if w05["sufficient_sample"] else None
        max_drawdown = w05["max_drawdown"] if w05["sufficient_sample"] else None
    else:
        volatility_change = primary["volatility_change"]
        max_drawdown = primary["max_drawdown"]

    exploratory = (
        fit_exploratory_downside_model(
            all_historical_events,
            analysis_date=analysis_date,
            query_symbol=symbol,
            query_event_type=event_type,
            query_event_status=event_status,
            query_severity=severity,
            window=primary_window,
            exclude_event_ids=exclude_event_ids,
        )
        if enable_exploratory_model and event_type in EVENT_TYPES
        else None
    )

    return {
        "sample_count": sample_count,
        "sufficient_sample": bool(primary["sufficient_sample"]),
        "expected_car": expected_car,
        "downside_probability": downside_probability,
        "volatility_change": volatility_change,
        "max_drawdown": max_drawdown,
        "impact_direction": impact_direction,
        "primary_window": primary["window"],
        "risk_metrics_window": "[0,+5]" if primary_window == "01" else primary["window"],
        "metric_nature": "historical_empirical_statistics",
        "window_metrics": window_metrics,
        "exploratory_prediction": exploratory,
    }
