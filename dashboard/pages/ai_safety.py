from datetime import date, datetime, timedelta
from html import escape

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from dashboard.components import charts, ui
from dashboard.services import api

ui.heading("AI 安全风险中心", "核查新闻证据、查看历史相似事件及市场表现。", "新闻与事件研究")
jump = st.session_state.pop("open_safety_case", None)
cases = {c["case_index"]: c for c in api.event_cases()}
if jump:
    found = next((i for i, c in cases.items() if c["input_request"]["symbol"] == jump[0]
                  and c["input_request"]["news"][0]["id"] == jump[1]), None)
    if found is not None:
        st.session_state["safety_case"] = found
        for field in ("symbol", "known", "title", "text", "url"):
            st.session_state.pop(f"risk_{field}_{found}", None)
        st.session_state[f"risk_date_{found}"] = date.fromisoformat(jump[2])
mode = st.selectbox("分析案例", [*cases, None], key="safety_case",
    format_func=lambda i: (f'{cases[i]["input_request"]["symbol"]} · {cases[i]["gold_title_zh"]}'
                           if i else "输入新新闻"))
case = cases.get(mode)
request = case["input_request"] if case else {}
article = (request.get("news") or [{}])[0]
today = date.today()
source = ui.source()
if case:
    st.caption(f'{article.get("source", "公开报道")} · {article["known_at"]} 公开　｜　依据原报道整理的新闻摘录')
else:
    st.caption("输入标题和正文后点击「分析新闻」。仅有日期的报道须在公开日之后分析。")
with st.container(border=True):
    fields = st.columns([1, 1, 1])
    symbol = fields[0].text_input("股票代码", request.get("symbol", "MSFT"), key=f"risk_symbol_{mode}").strip().upper()
    known = fields[1].date_input("公开日期", date.fromisoformat(article["known_at"]) if article else today - timedelta(days=1), key=f"risk_known_{mode}")
    day = fields[2].date_input("分析日期", date.fromisoformat(request["analysis_date"]) if case else today, key=f"risk_date_{mode}")
    title = st.text_input("新闻标题", article.get("title", ""), key=f"risk_title_{mode}").strip()
    text = st.text_area("新闻正文", article.get("text", ""), height=108, key=f"risk_text_{mode}").strip()
    with st.expander("新闻来源"):
        url = st.text_input("来源链接", article.get("url", ""), key=f"risk_url_{mode}").strip()
        ui.link(url)
    submitted = st.button("分析新闻", type="primary")
    if source == "live":
        st.caption("本机规则引擎根据当前文本识别事件、核对证据并检索历史相似事件。")
    else:
        st.caption("当前查看归档结果，修改文本后仅做关键词初筛。选择「本机分析」可重新计算。")

same_article = bool(case and symbol == request["symbol"] and known.isoformat() == article["known_at"]
                    and title == article["title"].strip() and text == article["text"].strip()
                    and url == (article.get("url") or ""))
key = (mode, source, symbol, known.isoformat(), day.isoformat(), title, text, url)
saved_key, saved = st.session_state.get("safety_result", (None, None))
result = saved if saved_key == key else None
if submitted or (case and same_article and (jump or not result)):
    st.session_state.pop("safety_result", None)
    result = None
    try:
        if not symbol or not title or not text:
            raise api.DashboardError("请填写股票代码、新闻标题和正文。")
        if url and not url.lower().startswith(("https://", "http://")):
            raise api.DashboardError("来源链接请使用 http:// 或 https://。")
        news = dict(article) if same_article else {"id": "custom_news", "title": title, "text": text,
                                                  "known_at": known.isoformat(), "url": url or None}
        with st.spinner("正在分析新闻…"):
            if source == "live":
                result = api.analyze_article(symbol, [news], day.isoformat())
            else:
                result = api.get_risk_analysis(symbol, [news], day.isoformat(), source="local")
        if same_article and day.isoformat() == request["analysis_date"] and result.get("status") == "ok":
            result["case_index"] = mode
            result["actual"] = case.get("actual_market_performance_reference")
        if source == "live":
            result["computed_at"] = datetime.now().strftime("%H:%M:%S")
        st.session_state["safety_result"] = (key, result)
    except api.DashboardError as exc:
        st.error(str(exc))
elif not result and case:
    st.info("输入已改变，请点击「分析新闻」重新计算。")
if result:
    st.caption(f'{result.get("symbol", "—")} · {result.get("analysis_date", "—")}　|　{result.get("source", "—")}')
    if result.get("computed_at") and result.get("status") == "ok":
        st.caption(f'本机计算完成 {result["computed_at"]}　·　{len(result.get("evidence") or [])} 条文本证据')
    ui.result_message(result)
    summary = st.columns(4)
    event = {True: "已识别", False: "未识别", None: "待核实"}.get(result.get("is_ai_event"), "待核实")
    if result.get("status") in {"abstained", "unavailable"}:
        event = api.RESULT_STATUSES[result["status"]]
    method = result.get("execution_mode") or result.get("method")
    if method:
        st.caption(f"分析方式 · {api.EXECUTION_MODES.get(method, method)}")
    summary[0].metric("AI 安全事件", event)
    severity = ui.risk_label(result.get("severity"))
    summary[1].metric("事件严重程度", severity)
    summary[2].metric("风险等级", ui.risk_label(result.get("risk_level")))
    summary[3].metric("成熟历史样本", ui.value(result.get("sample_count"), "{:g}"))
    type_ = result.get("event_type")
    relation = {"direct": "直接关联", "indirect": "间接关联", "unknown": "关系待核实"}.get(result.get("relation"), "关系未披露")
    side, impact = st.columns([1.05, 1], gap="medium")
    with side, st.container(border=True, key="safety-evidence"):
        st.subheader("风险判断与证据")
        type_label = escape(api.EVENT_TYPES.get(type_, type_ or "类型待核实"))
        st.markdown(f'{ui.risk_badge(result.get("risk_level"))}　{type_label}',
                    unsafe_allow_html=True)
        status = {"incident": "实际事件", "hazard": "潜在隐患"}.get(result.get("event_status"), "事件性质待核实")
        st.caption(f"{status} · {relation}")
        st.write(result.get("assessment") or "暂无风险评估。")
        if same_article and symbol == "AMZN":
            st.caption("原报道与企业回应对归因存在分歧。")
            ui.link("https://www.aboutamazon.com/news/aws/aws-service-outage-ai-bot-kiro", "查看 AWS 公开回应")
        for index, evidence in enumerate(result.get("evidence") or [], 1):
            quote = evidence.get("quote")
            if quote:
                st.text(quote)
                ui.link(evidence.get("url"), f"来源 {index}")
        credibility = result.get("credibility") or {}
        with st.expander("判断依据与信息充分性"):
            if credibility:
                st.write(f'证据定位 {"已核验" if credibility.get("evidence_verified") else "待核验"}　'
                         f'主体关联 {"已核验" if credibility.get("entity_verified") else "待核验"}')
                if credibility.get("conflict_detected"):
                    st.warning("发现来源冲突。")
            else:
                st.caption("信息充分性尚未核验。")
            for reason in result.get("rationale") or []:
                st.write(reason)
            if result.get("pit_audit"):
                st.json(result["pit_audit"], expanded=False)
    with impact, st.container(border=True, key="safety-impact"):
        st.subheader("历史市场影响")
        windows = result.get("window_metrics") or {}
        if windows:
            rows = []
            for window in windows.values():
                rows.append({
                    "窗口": window["window"], "样本": window["sample_count"],
                    "平均 CAR": ui.value(window.get("expected_car"), "{:+.2%}"),
                    "负 CAR 比例": ui.value(window.get("downside_probability"), "{:.1%}"),
                    "波动变化": ui.value(window.get("volatility_change"), "{:+.2%}"),
                    "最大回撤": ui.value(window.get("max_drawdown"), "{:.2%}"),
                    "方向": {"uncertain": "不确定", "negative": "偏负", "positive": "偏正"}.get(
                        window.get("impact_direction"), window.get("impact_direction") or "—"),
                })
            st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
            st.caption("CAR 为累计异常收益率。波动变化列表示年化波动率的绝对变化。")
        elif result.get("expected_car") is not None:
            st.markdown("**后端影响估计**")
            columns = st.columns(2)
            columns[0].metric("预计 CAR", ui.value(result.get("expected_car"), "{:+.2%}"))
            columns[1].metric("负异常收益概率", ui.value(result.get("downside_probability"), "{:.1%}"))
            columns[0].metric("波动率变化", ui.value(result.get("volatility_change"), "{:+.2%}"))
            columns[1].metric("最大回撤", ui.value(result.get("max_drawdown"), "{:.2%}"))
        if (windows and not any(w.get("sufficient_sample") for w in windows.values())
                or not windows and result.get("expected_car") is None):
            st.info("历史样本不足，暂无法形成可靠估计。")
        exploratory = result.get("exploratory_prediction") or {}
        if exploratory.get("available"):
            with st.expander("探索性基线"):
                st.metric("探索性负 CAR 概率", ui.value(exploratory.get("predicted_downside_probability"), "{:.1%}"))
                st.caption(exploratory.get("caveat", ""))
        if result.get("actual"):
            actual = result["actual"]
            st.markdown("**事后实际表现**")
            columns = st.columns(3)
            for col, window, key_ in zip(columns, ("[0,+1]", "[0,+5]", "[0,+20]"), ("car_01", "car_05", "car_020")):
                col.metric(f"CAR {window}", ui.value(actual.get(key_), "{:+.2%}"))
            st.caption("此处使用事件研究事后行情，独立于分析当时可用信息。")

    st.subheader("历史相似事件")
    similar = result.get("similar_events") or []
    if similar:
        table = pd.DataFrame([{"日期": item.get("event_date"), "企业": item.get("company"),
                               "事件": item.get("description"), "风险": ui.risk_label(item.get("risk_level")),
                               "CAR [0,+5]": ui.value(item.get("market_performance", {}).get("car_05"), "{:+.2%}"),
                               "相似度": ui.value(item.get("similarity"), "{:.0%}"),
                               "原始来源": item.get("source_url")}
                              for item in similar])
        selection = st.dataframe(table, hide_index=True, on_select="rerun", selection_mode="single-row",
                                 column_config={"原始来源": st.column_config.LinkColumn(display_text="打开")},
                                 key=f'similar_{mode}_{result.get("analysis_date")}')
        indices = selection.selection.rows
        if indices and indices[0] < len(similar):
            item = similar[indices[0]]
            with st.expander(item["description"], expanded=True):
                st.write(item.get("asof_facts"))
                ui.link(item.get("source_url"))
                st.json(item.get("market_performance", {}), expanded=False)
    else:
        st.caption("没有可展示的成熟相似历史案例。")
    if source == "live" and same_article and result.get("status") == "ok":
        if st.button("在交易页查看事件复盘"):
            st.session_state["trade_open_event"] = mode
            st.session_state["trade_open_date"] = day.isoformat()
            st.switch_page("pages/trading.py")

st.subheader("安全事件总体统计")
events = api.events()
if events.empty:
    st.info("当前环境缺少事件研究数据。")
else:
    stats = st.columns(4)
    for col, label, value in zip(stats, ["有效事件", "上市公司", "实际事件", "潜在隐患"],
                                 [len(events), events.ticker.nunique(), events.event_status.eq("incident").sum(),
                                  events.event_status.eq("hazard").sum()]):
        col.metric(label, int(value))
    t1, t2, t3, t4 = st.tabs(["事件类型", "严重程度与风险", "企业与时间线", "CAR 分组"])
    with t1:
        charts.bars(events["event_type"].map(lambda v: api.EVENT_TYPES.get(v, v)).value_counts().sort_values(),
                    horizontal=True, key="event_type")
    with t2:
        c1, c2 = st.columns(2)
        with c1:
            st.markdown("**历史事件严重程度**")
            charts.bars(events["severity"].map(ui.risk_label).value_counts(), key="event_severity")
        with c2:
            st.markdown("**三篇报道的归档风险等级**")
            levels = pd.Series([ui.risk_label(c["analysis_result"].get("risk_level")) for c in cases.values()], dtype=str)
            charts.bars(levels.value_counts(), key="event_risk")
    with t3:
        c1, c2 = st.columns(2)
        with c1:
            charts.bars(events["ticker"].value_counts(), key="event_companies")
        with c2:
            timeline = go.Figure(go.Scatter(x=events["known_at"], y=events["ticker"], text=events["title"],
                                           mode="markers", marker=dict(size=9, color=charts.BLUE)))
            charts.display(timeline, height=260, key="event_timeline")
    with t4:
        if "car_05" in events:
            grouped = events.groupby("severity")["car_05"].agg(["mean", "count"])
            grouped.index = [f"{ui.risk_label(level)} · N={row['count']:.0f}" for level, row in grouped.iterrows()]
            charts.bars(grouped["mean"], percent=True, key="event_car")
            st.caption("按严重程度比较平均 CAR [0,+5]。样本分布不均，图表用于历史描述。")
