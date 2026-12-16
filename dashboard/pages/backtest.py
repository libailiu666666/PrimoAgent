from datetime import date, timedelta

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from dashboard.components import charts, ui
from dashboard.services import api

ui.heading("策略回测分析", "对照真实历史组合与假设安全事件干预后的风险暴露。", "收益与风险")
source = ui.source()
styles = ["portfolio", "scenario", "stock"] if source == "local" else ["stock", "scenario"]
mode = st.selectbox("研究模式", styles, format_func={"portfolio": "真实历史 · 组合研究",
                    "scenario": "模拟安全事件压力测试", "stock": "真实历史 · 单股回放"}.get)
case_choices = {c["case_index"]: c for c in api.cases()}
c1, c2, c3, c4 = st.columns([1.45, 1, 1, .8], vertical_alignment="bottom")
case = None
if mode == "portfolio":
    c1.text_input("标的", "P5B · 等权融合组合", disabled=True)
    symbol = "PORTFOLIO"
    default_start, default_end = date(2022, 1, 3), date(2026, 9, 11)
elif mode == "scenario" and source == "local":
    selected_case = c1.selectbox("安全事件 / 股票", list(case_choices), index=1 if len(case_choices) > 1 else 0,
                                 format_func=lambda i: f'{case_choices[i]["input_request"]["symbol"]} · {case_choices[i]["gold_title_zh"]}')
    case = case_choices.get(selected_case)
    request = case.get("input_request", {}) if case else {}
    symbol = request.get("symbol", "TSLA")
    pivot = date.fromisoformat(request.get("analysis_date", "2024-04-25"))
    default_start, default_end = pivot - timedelta(days=30), pivot + timedelta(days=30)
else:
    symbol = c1.selectbox("股票代码", api.symbols(), key=f"backtest_symbol_{mode}")
    default_start, default_end = date(2025, 1, 1), date(2025, 6, 30)
start = c2.date_input("开始日期", default_start, key=f"start_{mode}_{symbol}")
end = c3.date_input("结束日期", default_end, key=f"end_{mode}_{symbol}")
cost = c4.number_input("成本 / bps", 0, 100, 10, disabled=mode != "scenario" and source == "local",
                       key=f"cost_{mode}_{source}")
filter_col, button_col = st.columns([3, 1], vertical_alignment="bottom")
selected_arms = filter_col.multiselect("展示策略", ["A", "B", "C"], ["A", "B", "C"])
run = button_col.button("开始回测", type="primary", width="stretch")
query = (source, mode, symbol, start.isoformat(), end.isoformat(), cost)
old = st.session_state.get("backtest_result")
should_load = run or (old is None and mode == "portfolio")
if should_load:
    try:
        with st.spinner("正在准备回测结果…"):
            result = api.get_backtest(symbol, start.isoformat(), end.isoformat(),
                                      "scenario" if mode == "scenario" else "replay",
                                      cost_bps=cost, case=case, source=source)
        st.session_state["backtest_result"] = (query, result)
    except api.DashboardError as exc:
        st.error(str(exc))

old = st.session_state.get("backtest_result")
if not old or old[0] != query:
    st.info("选择日期和策略后点击「开始回测」。")
    st.stop()
result = old[1]
st.caption(result.get("source", "回测结果"))
ui.result_message(result)
if result.get("event_date"):
    st.caption(f'虚线显示案例干预日 {result["event_date"]}。')
all_series = result.get("series", [])
series = [arm for arm in all_series if arm["id"] in selected_arms and not arm["points"].empty]
def table_row(arm):
    return {"策略": arm["label"], "累计收益": ui.value(arm.get("total_return"), "{:+.2%}"),
            "最大回撤": ui.value(arm.get("max_drawdown"), "{:.2%}"),
            "夏普比率": ui.value(arm.get("sharpe"), "{:.2f}"),
            "交易次数": ui.value(arm.get("n_trades"), "{:g}"),
            "AI 干预次数": ui.value(arm.get("interventions"), "{:g}"),
            "目标交易规模变化": ui.value(arm.get("size_change"), "{:+.0%}")}
if series:
    st.dataframe(pd.DataFrame([table_row(arm) for arm in series]), hide_index=True, width="stretch")
    nav, draw, comparison = st.tabs(["累计净值", "回撤曲线", "收益与风险比较"])
    with nav:
        charts.performance(series, "nav", result.get("event_date"))
    with draw:
        charts.performance(series, "drawdown", result.get("event_date"))
    with comparison:
        c1, c2 = st.columns(2)
        for col, field, label in ((c1, "total_return", "累计收益"), (c2, "max_drawdown", "最大回撤")):
            with col:
                st.markdown(f"**{label}**")
                values = pd.Series({arm["id"]: arm[field] for arm in series if arm.get(field) is not None}, dtype=float)
                charts.bars(values, percent=True, key=f"compare_{field}")
    reported_cost = result.get("cost_bps")
    if reported_cost is not None:
        st.caption(f"单边交易成本 {reported_cost:g} bps。历史区间按首个可用净值归一，夏普采用日收益、252 交易日年化。")
elif all_series:
    st.info("请选中有数据的策略以查看曲线。")

if mode == "portfolio" and source == "local":
    paired = api.paired_risk()
    if not paired.empty:
        with st.expander("传统风控前后配对 · 历史仓位"):
            data = paired.loc[paired["anchor_date"].between(start.isoformat(), end.isoformat()) & paired["base"].eq("w0")]
            if data.empty:
                st.caption("区间内没有配对决策记录。")
            else:
                fig = go.Figure()
                for key, label, color in (("r0_stock_exposure", "原始组合", charts.BLUE),
                                          ("r3_stock_exposure", "传统风控后", charts.INDIGO)):
                    fig.add_scatter(x=data["anchor_date"], y=data[key], mode="lines", name=label, line=dict(color=color))
                fig.update_yaxes(tickformat=".0%")
                charts.display(fig, key="exposure")

if mode in {"scenario", "stock"}:
    market, marks = api.chart_data(symbol, end.isoformat())
    available = market[market["date"].between(start.isoformat(), end.isoformat())] if not market.empty else market
    if not available.empty:
        st.subheader("行情与买卖点")
        fig = go.Figure()
        price_column = "adjClose" if mode == "scenario" and "adjClose" in available else "close"
        fig.add_scatter(x=available["date"], y=available[price_column], name="收盘价", line=dict(color=charts.BLUE))
        if mode == "stock" and not marks.empty:
            for direction, marker, color in (("BUY", "triangle-up", charts.GREEN), ("SELL", "triangle-down", charts.RED)):
                matches = available.merge(marks[marks["trading_signal"] == direction][["date"]], on="date")
                fig.add_scatter(x=matches["date"], y=matches[price_column], name=f"旧版信号 {direction}", mode="markers",
                                marker=dict(symbol=marker, color=color, size=8))
        for i, arm in enumerate(series):
            fills = arm.get("fills") or []
            if fills:
                fig.add_scatter(x=[fill["date"] for fill in fills], y=[fill["price"] for fill in fills],
                                text=[fill["direction"] for fill in fills], name=f'{arm["id"]} 模拟成交',
                                mode="markers", marker=dict(size=9, color=charts.PALETTE[i % 3], symbol="diamond-open"),
                                hovertemplate="%{text} · %{y:.2f}<extra></extra>")
        event = result.get("event_date")
        if event:
            fig.add_shape(type="line", x0=event, x1=event, y0=0, y1=1, xref="x", yref="paper",
                          line=dict(color=charts.RED, dash="dot", width=2))
        charts.display(fig, key="stock_marks")
