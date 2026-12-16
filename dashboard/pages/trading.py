from datetime import date
from html import escape

import streamlit as st

from dashboard.components import charts, ui
from dashboard.services import api

ui.heading("智能交易决策", "查看历史行情、智能体依据与 AI 风控前后的交易建议。", "交易工作台")
source = ui.source()
symbols = api.symbols()
case_options = {"META · 风控切换演示": ("META", "2025-05-28")}
case_options.update({f'{c["input_request"]["symbol"]} · {c["gold_title_zh"]}':
                     (c["input_request"]["symbol"], c["input_request"]["analysis_date"]) for c in api.cases()})
if source == "local":
    case_col, history_col = st.columns([1, 1])
    case_label = case_col.selectbox("快速演示案例", case_options, key="trade_case")
else:
    case_label = next(iter(case_options))
    history_col = st
default_symbol, default_day = case_options[case_label]
history = st.session_state.get("decisions", {})
record_id = history_col.selectbox("本次会话历史", [None, *reversed(history)],
                                 format_func=lambda key: (f'{history[key]["symbol"]} · {history[key]["analysis_date"]} · {key}'
                                                          if key else "当前分析"))
with st.container(border=True, key="trading-controls"):
    symbol_col, date_col, mode_col, submit_col = st.columns([1.1, 1.25, 1.2, .8], vertical_alignment="bottom")
    symbol = symbol_col.selectbox("股票代码", symbols, index=symbols.index(default_symbol),
                                  key=f"trade_symbol_{case_label}_{source}")
    choices = api.available_dates(symbol) if source == "local" else []
    initial_day = default_day if symbol == default_symbol else (choices[-1] if choices else default_day)
    if choices:
        initial_day = initial_day if initial_day in choices else choices[-1]
        chosen_day = date_col.date_input("分析日期", date.fromisoformat(initial_day),
                                         min_value=date.fromisoformat(choices[0]), max_value=date.fromisoformat(choices[-1]),
                                         key=f"trade_day_{case_label}_{symbol}")
        st.caption(f"行情覆盖 {choices[0]} 至 {choices[-1]} · {len(choices):,} 个可用交易日")
    else:
        chosen_day = date_col.date_input("分析日期", date.fromisoformat(initial_day),
                                         key=f"trade_day_{case_label}_{symbol}_{source}")
        if source == "local":
            st.caption("当前数据源暂无此标的行情。")
    mode = mode_col.selectbox("分析模式", ["scenario", "replay"] if source == "local" else ["replay", "scenario"],
                              format_func={"scenario": "模拟干预", "replay": "历史回放"}.get, key=f"trade_mode_{source}")
    run = submit_col.button("开始分析", type="primary", width="stretch")

if run or ("trade_result" not in st.session_state and source == "local"):
    try:
        with st.spinner("正在读取分析结果…"):
            decision = api.get_trading_decision(symbol, chosen_day.isoformat(), data_mode=mode, source=source)
        st.session_state["trade_result"] = decision
        st.session_state["trade_source"] = source
        ui.record(decision)
        if run and record_id:
            st.info("已保存新分析。将本次会话历史切回「当前分析」即可查看。")
    except api.DashboardError as exc:
        st.error(str(exc))

selected = history.get(record_id) if record_id else None
result = selected or (st.session_state.get("trade_result") if st.session_state.get("trade_source") == source else None)
if not result:
    st.info("选择标的和日期后开始分析。")
    st.stop()

symbol_used, used_day = result["symbol"], result["analysis_date"]
if (symbol, chosen_day.isoformat(), mode) != (symbol_used, used_day, result.get("data_mode")) and not selected:
    st.caption(f"当前展示 {symbol_used} · {used_day} 的上一次结果。点击「开始分析」更新。")
ui.result_message(result)
market, marks = api.chart_data(symbol_used, used_day, result)
on_day = market.loc[market["date"] == used_day] if not market.empty else market
day = on_day.iloc[-1] if not on_day.empty else {}
company = api.COMPANIES.get(symbol_used, symbol_used)
market_state = {"Bull": "偏多", "Bear": "偏空", "Neutral": "中性"}.get(result.get("regime"), "暂无记录")
st.markdown(f"**{company} · {symbol_used}**　{used_day}")
stats = st.columns(4)
stats[0].metric("分析日收盘 / USD", ui.value(day.get("close"), "${:,.2f}"))
stats[1].metric("日涨跌幅", ui.value(day.get("daily_change"), "{:+.2%}"))
stats[2].metric("成交量", ui.value(day.get("volume"), "{:,.0f}"))
stats[3].metric("市场状态", market_state)

plot_col, summary_col = st.columns([2.2, 1], gap="medium")
with plot_col, st.container(border=True, key="trading-price-panel"):
    st.subheader("行情与技术指标")
    charts.price_chart(market, marks)
with summary_col, st.container(border=True, key="trading-recommendation"):
    st.subheader("交易建议")
    st.caption(result.get("source", "—"))
    pair = all(result.get(key) is not None for key in ("base_signal", "final_signal", "base_position", "final_position")) and bool(result.get("position_unit"))
    enabled = st.toggle("启用 AI 安全风控", value=True, disabled=not pair, key=f'ai_toggle_{result["decision_id"]}')
    signal = (result.get("final_signal") if enabled else result.get("base_signal")) if pair else (result.get("legacy_signal") or result.get("final_signal"))
    signal_class = signal if signal in api.SIGNALS else "unknown"
    st.markdown(
        f'<div class="decision-meta"><div class="signal signal-{signal_class}">{escape(signal or "—")} '
        f'{escape(api.SIGNALS.get(signal, ""))}</div>{ui.risk_badge(result.get("risk_level"))}</div>',
        unsafe_allow_html=True,
    )
    st.caption(f"置信度 {ui.value(result.get('confidence'), '{:.0%}')}")
    if pair:
        unit = {"available_cash_pct": "占可用现金比例", "portfolio_pct": "占组合比例"}.get(result["position_unit"])
        st.caption(unit or result["position_unit"])
        current = result["final_position"] if enabled else result["base_position"]
        st.metric("当前交易比例", ui.value(current, "{:g}%"))
        rows = []
        for label, key, color in (("原始交易", "original_position", "#839fc9"),
                                  ("传统风控后", "base_position", "#3974cd"),
                                  ("AI 安全风控后", "final_position", "#4f58bd")):
            amount = result.get(key)
            if amount is None:
                continue
            bar = max(0, min(100, float(amount)))
            rows.append(f'<div><div class="bar-label"><span>{label}</span><b>{float(amount):g}%</b></div>'
                        f'<div class="rail"><span style="width:{bar}%;background:{color}"></span></div></div>')
        st.markdown('<div class="decision-bars">' + "".join(rows) + "</div>", unsafe_allow_html=True)
        if enabled and result["base_signal"] == result["final_signal"] == "BUY" and result["base_position"] > 0:
            change = result["final_position"] / result["base_position"] - 1
            st.caption(f"新增买入规模相对变化 {change:+.0%}")
        elif enabled and result["base_signal"] != result["final_signal"]:
            st.caption(f'{result["base_signal"]} → {result["final_signal"]}')
    elif result.get("legacy_position") is not None:
        st.caption(f'历史记录比例 {result["legacy_position"]:g} · 单位未提供')
    reason = result.get("reason") or "暂无决策说明。"
    st.write(reason if enabled or not pair else "当前使用传统风控结果。")
    if st.button("查看决策审计", width="stretch"):
        st.session_state["audit_selection"] = result["decision_id"]
        st.switch_page("pages/audit.py")

st.subheader("七个智能体的分析结果")
st.caption("历史、规则、模拟和数据不足状态随记录显示。")
agents = {api.ALIASES.get(key, key): val for key, val in (result.get("agent_results") or {}).items()}
left, right = st.columns(2)
for i, (key, label) in enumerate(api.AGENTS.items()):
    entry = agents.get(key) or {}
    state = entry.get("状态") or {
        "pending": "等待分析", "running": "分析中", "ok": "分析完成", "completed": "分析完成",
        "error": "分析失败", "failed": "分析失败", "no_data": "数据不足",
    }.get(entry.get("status"), "分析完成" if entry else "数据不足")
    with (left if i % 2 == 0 else right).expander(f"{label}　·　{state}"):
        if entry:
            ui.details({k: v for k, v in entry.items() if k not in {"状态", "status"}})
        else:
            st.caption("这条记录暂无该阶段输出。")
