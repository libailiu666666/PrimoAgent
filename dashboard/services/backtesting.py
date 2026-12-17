"""Frozen portfolio curves and a separately labelled single-stock scenario."""
import math

import pandas as pd

from dashboard.services import local_data as local

ARM_LABELS = {"A": "原始策略", "B": "传统风控", "C": "传统＋AI 安全风控"}
SCENARIO_CUT = 0.30


def metrics(frame):
    returns = frame["nav"].pct_change().dropna()
    deviation = returns.std()
    return {
        "total_return": frame["nav"].iloc[-1] / frame["nav"].iloc[0] - 1,
        "max_drawdown": frame["drawdown"].min(),
        "sharpe": returns.mean() / deviation * math.sqrt(252) if pd.notna(deviation) and deviation > 0 else None,
    }


def frozen(start, end):
    archive = local.nav_archive()
    group = archive.get("group2_p5b_risk_10strategies", {})
    trades = local.csv_file(local.HANDOFF / "trading/p5b_results.csv")
    results = []
    for arm, strategy in [("A", "w0_r0"), ("B", "w0_r3")]:
        if strategy not in group:
            continue
        data = group[strategy]["series"]
        frame = pd.DataFrame(data) if isinstance(data[0], dict) else pd.DataFrame({
            "date": archive["dates"], "nav": data, "drawdown": group[strategy]["drawdown"],
        })
        frame = frame[frame["date"].between(start, end)].copy()
        if len(frame) < 2:
            continue
        frame["nav"] /= frame["nav"].iloc[0]
        frame["drawdown"] = frame["nav"] / frame["nav"].cummax() - 1
        trade_count = None
        if not trades.empty:
            folds = trades.loc[trades["strategy"].eq(strategy) & trades["cost_bps"].eq(archive["cost_bps"])]
            complete = folds["test_start"].ge(start) & folds["test_end"].le(end)
            touching = folds["test_start"].le(end) & folds["test_end"].ge(start)
            if complete.any() and complete.equals(touching):
                trade_count = int(folds.loc[complete, "n_trades"].sum())
        results.append({
            "id": arm, "label": f"{arm} · {ARM_LABELS[arm]} ({strategy})", "points": frame,
            "n_trades": trade_count, "interventions": None, "size_change": None, **metrics(frame),
        })
    return {
        "status": "ok" if results else "no_data", "series": results,
        "commission_bps": archive.get("cost_bps") if archive else None, "slippage_bps": 0 if archive else None,
        "matched_events": None, "source": "真实历史 · P5B 组合回测",
        "message": "交付数据覆盖原始组合和传统风控组合。当前区间没有真实 AI 风控策略 C。",
    }


def simulate(symbol, start, end, commission_bps, case, *, slippage_bps=0):
    """Buy fixed allocations, then reduce only C at the eligible session open."""
    empty = {"status": "no_data", "series": [], "commission_bps": commission_bps, "slippage_bps": slippage_bps, "matched_events": 0,
             "source": "模拟压力测试"}
    eligible = case.get("input_request", {}).get("analysis_date") if case else None
    prices = local.market(symbol)
    columns = {"date", "adjOpen", "adjClose"}
    if not eligible or not columns.issubset(prices.columns):
        return {**empty, "message": "缺少匹配的安全案例或复权开收盘价格。"}
    prices = prices[prices["date"].between(start, end)].dropna(subset=["adjOpen", "adjClose"])
    first_eligible = prices.loc[prices["date"] >= eligible, "date"]
    if len(prices) < 3 or first_eligible.empty or prices.iloc[0]["date"] >= eligible:
        return {**empty, "message": "该区间没有完整的模拟窗口。请选择同时覆盖事件前及事件可执行日的日期。"}
    event_date = first_eligible.iloc[0]
    arms = []
    for arm, weight in [("A", .60), ("B", .50), ("C", .50)]:
        nav = [{"date": prices.iloc[0]["date"], "nav": 1.0}]
        fills = []
        cash, quantity = 1., 0.
        for i, row in enumerate(prices.itertuples(index=False)):
            if i == 0 or (arm == "C" and row.date == event_date):
                equity = cash + quantity * row.adjOpen
                target = weight if i == 0 else weight * SCENARIO_CUT
                updated = equity * target / row.adjOpen
                direction = "BUY" if updated > quantity else "SELL"
                fill_price = row.adjOpen * (1 + (1 if direction == "BUY" else -1) * slippage_bps / 10000)
                change = (updated - quantity) * fill_price
                cash -= change + abs(change) * commission_bps / 10000
                quantity = updated
                fills.append({"date": row.date, "price": fill_price, "direction": direction})
            nav.append({"date": row.date, "nav": cash + quantity * row.adjClose})
        frame = pd.DataFrame(nav)
        frame["drawdown"] = frame["nav"] / frame["nav"].cummax() - 1
        arms.append({"id": arm, "label": f"{arm} · {ARM_LABELS[arm]}", "points": frame.iloc[1:],
                     "n_trades": len(fills), "interventions": int(arm == "C"),
                     "size_change": SCENARIO_CUT - 1 if arm == "C" else 0., "fills": fills,
                     **metrics(frame)})
    return {**empty, "status": "ok", "series": arms, "matched_events": 1,
            "event_date": event_date,
            "message": "行情使用真实复权价格。A/B 初始配置假设为 60%/50%，C 在案例可执行日开盘将目标仓位从 50% 调至 15%。成交和策略表现均为情景模拟。"}
