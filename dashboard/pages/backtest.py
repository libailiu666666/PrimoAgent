from datetime import date, timedelta

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from dashboard.components import charts, ui
from dashboard.services import api

ui.heading("策略回测分析", "对照真实历史组合与假设安全事件干预后的风险暴露。", "收益与风险")
styles = ["portfolio", "stock", "scenario"] if api.live_available() else ["portfolio", "scenario"]
mode = st.selectbox("研究模式", styles, format_func={"portfolio": "真实历史 · 组合研究",
                    "scenario": "压力测试 · 假设风控干预", "stock": "真实历史 · 单股回放"}.get)
source = "live" if mode == "stock" else "local"
if mode == "stock":
    st.caption("使用历史库逐日计算，不额外加入事件复盘中选取的报道。未触发调整时，B、C 曲线可能重合。")
elif mode == "scenario":
    st.caption("使用历史价格和假设的仓位变化，对比不同风险敞口的影响。")
else:
    st.caption("按区间查看已完成的历史组合研究，比较原始策略与传统风控。")
case_choices = {c["case_index"]: c for c in api.cases()}
c1, c2, c3, c4, c5 = st.columns([1.45, 1, 1, .8, .8], vertical_alignment="bottom")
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
    symbol = c1.selectbox("股票代码", api.symbols(), index=api.symbols().index("TSLA") if "TSLA" in api.symbols() else 0, key=f"backtest_symbol_{mode}")
    default_start, default_end = date(2024, 4, 22), date(2024, 5, 3)
start = c2.date_input("开始日期", default_start, key=f"start_{mode}_{symbol}")
end = c3.date_input("结束日期", default_end, key=f"end_{mode}_{symbol}")
fixed_cost = mode != "scenario" and source == "local"
commission = c4.number_input("手续费 / bps", 0, 100, 10, disabled=fixed_cost, key=f"commission_{mode}_{source}")
slippage = c5.number_input("滑点 / bps", 0, 100, 10 if source == "live" else 0,
                           disabled=fixed_cost, key=f"slippage_{mode}_{source}")
filter_col, button_col = st.columns([3, 1], vertical_alignment="bottom")
arms = ["A", "B"] if mode == "portfolio" else ["A", "B", "C"]
selected_arms = filter_col.multiselect("展示策略", arms, arms, key=f"arms_{mode}")
run = button_col.button("开始回测", type="primary", width="stretch")
query = (source, mode, symbol, start.isoformat(), end.isoformat(), commission, slippage)
old = st.session_state.get("backtest_result")
should_load = run or ((not old or old[0][:2] != query[:2]) and (mode != "stock" or (end - start).days <= 15))
if should_load:
    try:
        with st.spinner("正在准备回测结果…"):
            result = api.get_backtest(symbol, start.isoformat(), end.isoformat(),
                                      "scenario" if mode == "scenario" else "replay",
                                      commission_bps=commission, slippage_bps=slippage, case=case, source=source)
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
protocol = result.get("protocol") or {}
risk_audit = result.get("risk_audit") or {}
actual_commission, actual_slippage = result.get("commission_bps"), result.get("slippage_bps")
if actual_commission is not None or actual_slippage is not None:
    st.caption(f'实际采用的单边成本 · 手续费 {ui.value(actual_commission, "{:g} bps")} · '
               f'滑点 {ui.value(actual_slippage, "{:g} bps")}')
if result.get("data_mode") == "replay" and risk_audit.get("formal_experiment_eligible") is False:
    st.info("真实历史回测的 AI 风控部分未达到正式实验资格。请结合风险覆盖与研究结论状态解读。")
caveats = result.get("caveats") or []
for caveat in [caveats] if isinstance(caveats, str) else caveats:
    st.warning(caveat)
if protocol:
    with st.expander("回测协议"):
        timing = protocol.get("execution_timing")
        ui.details({"初始资金": protocol.get("initial_cash"), "止损阈值": ui.value(protocol.get("stop_loss_pct"), "{:.1%}"),
                    "执行时点": "T 日收盘生成信号，下一交易日开盘成交"
                    if timing == "T_close_signal_to_T_plus_1_open_fill" else timing,
                    "行情来源": protocol.get("market_data_source"), "新闻来源": protocol.get("news_data_source"),
                    "基础信号来源": protocol.get("base_signal_source"),
                    "AI 风险来源": protocol.get("ai_safety_risk_source"),
                    "日历规则": protocol.get("calendar_policy"), "价格与公司行动": protocol.get("price_and_corporate_action_policy"),
                    "行情与新闻时点已核验": protocol.get("market_and_news_pit_verified"),
                    "无未来数据检查": protocol.get("pit_no_lookahead")})
if risk_audit:
    with st.expander("AI 风险与执行审计"):
        rates = {"已验证风险覆盖率": "risk_coverage_rate", "评估覆盖率": "assessment_coverage_rate",
                 "事件覆盖率": "event_coverage_rate"}
        ui.details({label: ui.value(risk_audit.get(key), "{:.1%}") for label, key in rates.items()})
        audit_fields = {"正式实验资格": "formal_experiment_eligible", "研究结论状态": "research_conclusion_status",
                        "未达正式资格原因": "formal_experiment_disqualifiers", "弃权天数": "abstained_days",
                        "风险不可用或错误天数": "unavailable_or_error_days", "未知风险天数": "unknown_days",
                        "时点违规次数": "time_violation_count", "AI 决策调整次数": "ai_decision_adjustments",
                        "有执行机会的调整次数": "executable_ai_adjustments", "实际执行影响次数": "actual_execution_impact_count",
                        "拦截的计划买入": "blocked_planned_buys", "买入金额缩减": "buy_notional_reduction",
                        "时点证明限制": "time_proof_limitations", "流水线失败天数": "pipeline_failure_days"}
        ui.details({label: risk_audit.get(key) for label, key in audit_fields.items()})
if result.get("event_date"):
    st.caption(f'虚线显示案例干预日 {result["event_date"]}。')
all_series = result.get("series", [])
series = [arm for arm in all_series if arm["id"] in selected_arms]
curves = [arm for arm in series if {"date", "nav"}.issubset(arm["points"].columns) and not arm["points"].empty]
def table_row(arm):
    return {"策略": arm["label"], "累计收益": ui.value(arm.get("total_return"), "{:+.2%}"),
            "最大回撤": ui.value(arm.get("max_drawdown"), "{:.2%}"),
            "夏普比率": ui.value(arm.get("sharpe"), "{:.2f}"),
            "交易次数": ui.value(arm.get("n_trades"), "{:g}"),
            "AI 决策调整次数": ui.value(arm.get("interventions"), "{:g}"),
            "买入金额缩减": ui.value(arm.get("buy_notional_reduction"), "{:,.2f}"),
            "目标交易规模变化": ui.value(arm.get("size_change"), "{:+.0%}")}
if series:
    table = pd.DataFrame([table_row(arm) for arm in series])
    st.dataframe(table.loc[:, table.ne("—").any()], hide_index=True, width="stretch")
if curves:
    nav, draw, comparison = st.tabs(["累计净值", "回撤曲线", "收益与风险比较"])
    with nav:
        charts.performance(curves, "nav", result.get("event_date"))
    with draw:
        charts.performance(curves, "drawdown", result.get("event_date"))
    with comparison:
        c1, c2 = st.columns(2)
        for col, field, label in ((c1, "total_return", "累计收益"), (c2, "max_drawdown", "最大回撤")):
            with col:
                st.markdown(f"**{label}**")
                values = pd.Series({arm["id"]: arm[field] for arm in series if arm.get(field) is not None}, dtype=float)
                charts.bars(values, percent=True, key=f"compare_{field}")
elif series:
    st.info("当前策略暂无可绘制的净值数据。")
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
    backend_prices = next((arm["points"][["date", "close"]].dropna() for arm in all_series
                           if {"date", "close"}.issubset(arm["points"].columns)), pd.DataFrame())
    if not backend_prices.empty:
        available = backend_prices[backend_prices["date"].between(start.isoformat(), end.isoformat())]
    if not available.empty or any(arm.get("fills") for arm in series):
        st.subheader("行情与买卖点")
        fig = go.Figure()
        price_column = "adjClose" if mode == "scenario" and "adjClose" in available else "close"
        if not available.empty:
            fig.add_scatter(x=available["date"], y=available[price_column], name="收盘价", line=dict(color=charts.BLUE))
        if source == "local" and mode == "stock" and not marks.empty and not available.empty:
            for direction, marker, color in (("BUY", "triangle-up", charts.GREEN), ("SELL", "triangle-down", charts.RED)):
                matches = available.merge(marks[marks["trading_signal"] == direction][["date"]], on="date")
                fig.add_scatter(x=matches["date"], y=matches[price_column], name=f"旧版信号 {direction}", mode="markers",
                                marker=dict(symbol=marker, color=color, size=8))
        for i, arm in enumerate(series):
            fills = [fill for fill in arm.get("fills") or [] if start.isoformat() <= fill["date"] <= end.isoformat()]
            if fills:
                fill_label = "情景成交" if mode == "scenario" or result.get("data_mode") == "mock" else "历史回测成交"
                fig.add_scatter(x=[fill["date"] for fill in fills], y=[fill["price"] for fill in fills],
                                text=[fill["direction"] for fill in fills], name=f'{arm["id"]} {fill_label}',
                                mode="markers", marker=dict(size=9, color=charts.PALETTE[i % 3], symbol="diamond-open"),
                                hovertemplate="%{text} · %{y:.2f}<extra></extra>")
        event = result.get("event_date")
        if event:
            fig.add_shape(type="line", x0=event, x1=event, y0=0, y1=1, xref="x", yref="paper",
                          line=dict(color=charts.RED, dash="dot", width=2))
        charts.display(fig, key="stock_marks")
