from datetime import date
from html import escape

import streamlit as st

from dashboard.components import charts, ui
from dashboard.services import api

ui.heading("智能交易决策", "查看历史行情、智能体依据与 AI 风控前后的交易建议。", "交易工作台")
source = ui.source()
cases = {c["case_index"]: c for c in api.event_cases()}
history = st.session_state.get("decisions", {})
jump = st.session_state.pop("trade_open_event", None)
if jump in cases and source == "live":
    st.session_state["trade_view_live"] = "event"
    st.session_state["trade_event"] = jump
    st.session_state["trade_history"] = None
    st.session_state.pop(f"event_day_{jump}", None)
views = (["event", "replay"] if cases else ["replay"]) if source == "live" else ["replay", "scenario"]
col, right = st.columns(2)
last_mode = st.session_state.get(f"last_mode_{source}")
mode = col.selectbox("研究方式", views, key=f"trade_view_{source}",
                     index=views.index(last_mode) if last_mode in views else 0,
                     format_func={"event": "事件复盘", "replay": "单日历史回放",
                                  "scenario": "压力测试 · 假设风险与订单"}.get)
st.session_state[f"last_mode_{source}"] = mode
record_id = right.selectbox("本次会话历史", [None, *reversed(history)], key="trade_history",
    format_func=lambda key: (f'{history[key]["symbol"]} · {history[key]["analysis_date"]} · {key}'
                              if key else "当前分析"))
with st.container(border=True, key="trading-controls"):
    left, middle, action = st.columns([2.4, 1.3, 1], vertical_alignment="bottom")
    if mode == "event":
        last_case = st.session_state.get("last_case")
        index = left.selectbox("历史报道", list(cases), key="trade_event",
            index=list(cases).index(last_case) if last_case in cases else 0,
            format_func=lambda i: f'{cases[i]["input_request"]["symbol"]} · {cases[i]["gold_title_zh"]}')
        st.session_state["last_case"] = index
        request = cases[index]["input_request"]
        article = request["news"][0]
        symbol = request["symbol"]
        known = date.fromisoformat(article["known_at"])
        dates = [s for s in api.available_dates(symbol) if 0 < (date.fromisoformat(s) - known).days <= 7]
        dates = dates or [request["analysis_date"]]
        if jump:
            target = st.session_state.pop("trade_open_date", None)
            if target in dates:
                st.session_state[f"event_day_{index}"] = target
            elif target:
                st.caption("所选日期不在事件窗口内，已切换到下方复盘交易日。")
        last_date = st.session_state.get(f"last_date_{index}")
        default_day = dates[-1] if symbol == "TSLA" else dates[0]
        day = middle.selectbox("复盘交易日", dates,
                               index=dates.index(last_date if last_date in dates else default_day),
                               key=f"event_day_{index}")
        st.session_state[f"last_date_{index}"] = day
    else:
        if mode == "scenario":
            symbol, day = "META", "2025-05-28"
            left.markdown("**META · 高风险冲击**")
            middle.write(day)
        else:
            names = api.symbols()
            symbol = left.selectbox("股票代码", names, index=names.index("META") if "META" in names else 0)
            dates = api.available_dates(symbol)
            default = "2025-05-28" if "2025-05-28" in dates or not dates else dates[-1]
            day = middle.date_input("分析日期", date.fromisoformat(default),
                min_value=date.fromisoformat(dates[0]) if dates else None,
                max_value=date.fromisoformat(dates[-1]) if dates else None, key=f"stock_{symbol}").isoformat()
    run = action.button("开始分析", type="primary", width="stretch")
    if mode == "event":
        st.caption(f'{known} · {article.get("source", "公开报道")}　｜　选取公开后七日内的交易日，用指定报道单独评估风险。')
    elif mode == "scenario":
        st.caption("假设原计划以 60% 可用现金买入，观察高风险信号的影响。")
    else:
        st.caption("仅使用历史库当时已有的数据，不额外加入指定报道。")

query = (source, mode, symbol, day, index if mode == "event" else None)
if run or jump or (not record_id and st.session_state.get("trade_query") != query):
    try:
        with st.spinner("核验信息时间，计算交易信号与风险…"):
            if mode == "event":
                decision = api.event_decision(request, day)
            else:
                decision = api.get_trading_decision(symbol, day, data_mode=mode, source=source)
        if mode == "scenario":
            decision["source"] = "压力测试 · 假设买入计划"
        st.session_state.update(trade_result=decision, trade_query=query)
        ui.record(decision)
        if run and record_id:
            st.info("已记录新结果。切换至「当前分析」查看。")
    except api.DashboardError as exc:
        st.session_state.pop("trade_query", None)
        st.error(str(exc))
        st.stop()
result = history.get(record_id) or st.session_state["trade_result"]
symbol_used, used_day = result["symbol"], result["analysis_date"]
analysis = result.get("event_analysis")
if analysis:
    original = result["event_article"]
    st.markdown(f'**{symbol_used}　·　{used_day}**　{api.EVENT_TYPES.get(analysis.get("event_type"), "事件分析")}　'
                f'｜　{ui.risk_label(analysis.get("risk_level"))}风险　｜　{analysis.get("sample_count", 0)} 个成熟相似事件')
    with st.expander("新闻证据与判断依据"):
        st.text(original["title"])
        st.write(analysis.get("assessment"))
        for item in analysis.get("evidence", []):
            if item.get("quote"):
                st.text(item["quote"])
        ui.link(original.get("url"))
        st.caption("归档报道按当时信息重新分析，仅用于单事件复盘，不计入连续策略回测。")
    if st.button("查看 AI 安全分析"):
        st.session_state["open_safety_case"] = (symbol_used, original["id"], used_day)
        st.switch_page("pages/ai_safety.py")
ui.result_message(result)
warnings = result.get("warnings") or []
for warning in [warnings] if isinstance(warnings, str) else warnings:
    st.warning(warning)
market, marks = api.chart_data(symbol_used, used_day, result)
on_day = market.loc[market["date"] == used_day] if not market.empty else market
day = on_day.iloc[-1] if not on_day.empty else {}
company = api.COMPANIES.get(symbol_used, symbol_used)
market_state, regime_score = api.market_regime(result)
st.markdown(f"**{company} · {symbol_used}**　{used_day}")
stats = st.columns(4)
stats[0].metric("分析日收盘 / USD", ui.value(day.get("close"), "${:,.2f}"))
stats[1].metric("日涨跌幅", ui.value(day.get("daily_change"), "{:+.2%}"))
stats[2].metric("成交量", ui.value(day.get("volume"), "{:,.0f}"))
stats[3].metric("市场状态", market_state)
if (score_text := ui.value(regime_score, "{:.4f}")) != "—":
    stats[3].caption(f"状态评分 {score_text}")

plot_col, summary_col = st.columns([2.2, 1], gap="medium")
with plot_col, st.container(border=True, key="trading-price-panel"):
    st.subheader("行情与技术指标")
    charts.price_chart(market, marks)
with summary_col, st.container(border=True, key="trading-recommendation"):
    st.subheader("交易建议")
    st.caption(result.get("source", "—"))
    pair = api.has_decision_pair(result)
    decision_id = result["decision_id"]
    enabled = st.toggle("启用 AI 安全风控", value=pair and ui.decision_preference(decision_id),
                        disabled=not pair, key=f"ai_toggle_{decision_id}")
    if pair:
        ui.save_decision_preference(decision_id, enabled)
    current = api.selected_decision(result, enabled)
    signal = current["signal"]
    signal_class = signal if signal in api.SIGNALS else "unknown"
    st.markdown(
        f'<div class="decision-meta"><div class="signal signal-{signal_class}">{escape(signal or "—")} '
        f'{escape(api.SIGNALS.get(signal, ""))}</div>{ui.risk_badge(result.get("risk_level"))}</div>',
        unsafe_allow_html=True,
    )
    st.caption(f"置信度 {ui.value(result.get('confidence'), '{:.0%}')}")
    unit = result.get("position_unit")
    if unit:
        st.caption(api.POSITION_UNITS.get(unit, unit))
    if pair:
        st.metric("当前交易比例", ui.value(current["position"], "{:g}%"))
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
    reason = current["reason"] or "暂无决策说明。"
    if analysis and pair:
        if result["base_signal"] != "BUY":
            st.caption("风控只缩减新增买入，本次基础信号不涉及买入。")
        if enabled and current["ai_adjusted"]:
            st.success(f'计划买入比例从 {result["base_position"]:g}% 调至 {result["final_position"]:g}%。')
        elif not enabled:
            st.caption("正在查看传统风控方案。")
    if not analysis:
        for item in reason if isinstance(reason, list) else [reason]:
            st.write(item)
    if st.button("查看决策审计", width="stretch"):
        ui.open_audit(decision_id)

st.subheader("七个智能体的分析结果")
st.caption("展开各环节查看数据来源、判断依据和处理结果。")
agents = api.normalized_agents(result)
left, right = st.columns(2)
for i, (key, label) in enumerate(api.AGENTS.items()):
    entry = agents.get(key) or {}
    state = entry.get("状态") or {
        "pending": "等待分析", "running": "分析中", "ok": "分析完成", "completed": "分析完成",
        "error": "分析失败", "failed": "分析失败", "no_data": "数据不足",
        **api.RESULT_STATUSES,
    }.get(entry.get("status"), "分析完成" if entry else "数据不足")
    with (left if i % 2 == 0 else right).expander(f"{label}　·　{state}"):
        if entry:
            ui.agent_details(entry)
        else:
            st.caption("这条记录暂无该阶段输出。")
if "scenario_preset" in agents:
    with st.expander("压力测试参数"):
        ui.agent_details(agents["scenario_preset"])
