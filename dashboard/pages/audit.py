import pandas as pd
import streamlit as st

from dashboard.components import ui
from dashboard.services import api

ui.heading("决策审计", "核对决策时点、新闻依据与风险调整。", "Decision Passport")
session = st.session_state.get("decisions", {})
selected_id = st.session_state.get("audit_selection")
tab, research = st.tabs(["本次会话决策", "历史组合 Passport"])

with tab:
    if not session:
        st.info("在智能交易决策页运行一次分析后，这里会显示该笔决策。")
        if st.button("打开交易工作台"):
            st.switch_page("pages/trading.py")
    else:
        rows = list(reversed(session.values()))
        views = {row["decision_id"]: api.selected_decision(row, ui.decision_preference(row["decision_id"]))
                 for row in rows}
        frame = pd.DataFrame([{"决策编号": row["decision_id"], "分析日": row["analysis_date"], "标的": row["symbol"],
                               "记录时间 (UTC)": row.get("requested_at"),
                               "原始决策": row.get("original_signal"),
                               "当前方案": views[row["decision_id"]]["label"],
                               "当前建议": views[row["decision_id"]]["signal"],
                               "当前比例": views[row["decision_id"]]["position"],
                               "AI 风险": ui.risk_label(row.get("risk_level")),
                               "当前方案应用 AI 调整": {True: "是", False: "否"}.get(
                                   views[row["decision_id"]]["ai_adjusted"], "未记录"),
                               "来源": row.get("source")} for row in rows])
        chosen = st.dataframe(frame, hide_index=True, on_select="rerun", selection_mode="single-row",
                              key=f'audit_table_{st.session_state.get("audit_generation", 0)}')
        active = chosen.selection.rows[0] if chosen.selection.rows else 0
        fallback = session.get(selected_id, rows[0])
        result = rows[active] if chosen.selection.rows and active < len(rows) else fallback
        current = views[result["decision_id"]]
        st.subheader(f'{result["symbol"]} · {result["analysis_date"]}')
        st.caption(f'{result["decision_id"]}　|　{result.get("source", "—")}')
        st.graphviz_chart("""
        digraph {
            rankdir=LR; graph [bgcolor=transparent]; node [shape=box style="rounded,filled" color="#c8dbf6" fillcolor="#EDF4FF"];
            "行情采集" -> "技术与新闻" -> "原始交易" -> "综合风控" -> "最终决策";
            "AI 安全识别" -> "市场影响" -> "综合风控";
        }
        """)
        if result.get("event_analysis"):
            article = result["event_article"]
            st.markdown("**风险信息来源**")
            st.text(article["title"])
            st.caption(f'报道公开日 {article["known_at"]}　·　决策日 {result["analysis_date"]}　·　指定新闻的单事件复盘')
            ui.link(article.get("url"))
            with st.expander("信息时点与证据核验"):
                st.json(result.get("pit_check", {}))
                st.json(result["event_analysis"].get("evidence", []))
        agents = api.normalized_agents(result)
        for key, label in api.AGENTS.items():
            item = agents.get(key)
            with st.expander(label):
                if item:
                    ui.agent_details(item)
                else:
                    st.caption("此阶段暂无可追溯记录。")
        with st.expander("最终决策与执行", expanded=True):
            unit = result.get("position_unit")
            ui.details({"当前方案": current["label"], "当前建议": current["signal"], "当前比例": current["position"],
                        "比例单位": api.POSITION_UNITS.get(unit, unit),
                        "当前方案应用 AI 调整": {True: "是", False: "否"}.get(current["ai_adjusted"], "未记录"),
                        "当前方案原因": current["reason"], "来源": result.get("source"),
                        "决策分析日期": result.get("analysis_date"),
                        "记录时间 (UTC)": result.get("requested_at"),
                        "后端成交记录": result.get("execution") or "单日研究仅生成交易计划"})
        with st.expander("原始分析 · 两种风控方案"):
            ui.details({"原始交易": result.get("original_signal"), "原始比例": result.get("original_position"),
                        "传统风控后": result.get("base_signal"), "传统风控后比例": result.get("base_position"),
                        "AI 风控后": result.get("final_signal"), "AI 风控后比例": result.get("final_position"),
                        "AI 风控方案依据": result.get("reason")})

with research:
    records = api.passports()
    if not records:
        st.info("当前仓库没有 Passport 文件。")
    else:
        official = {k: v for k, v in records.items() if v.get("replay_label")}
        scope = st.radio("筛选档案", ["精选回放", "全部历史"], horizontal=True, index=int(not official))
        shown = official if scope == "精选回放" else records
        query = st.text_input("按编号、日期或研究类别查找", placeholder="例如 2022-01 或 w0")
        rows = []
        for passport_id, p in shown.items():
            body = p["decision_body"]
            stamp = body["data_time"]["anchor_date"]
            risk = body.get("risk") or {}
            label = p.get("replay_label") or body["base"]
            method = str(risk.get("risk_method") or "")
            search = f"{passport_id} {stamp} {label} {method}"
            if query.strip().casefold() in search.casefold():
                rows.append({"编号": passport_id, "日期": stamp, "研究组合 / 案例": label, "传统风控": method,
                             "成交笔数": (p.get("execution") or {}).get("n_fills")})
        rows.sort(key=lambda row: row["日期"], reverse=True)
        st.caption(f"{len(rows):,} 条记录 · 展示前 250 条，可用筛选定位其他档案。")
        if rows:
            result = st.dataframe(pd.DataFrame(rows[:250]), hide_index=True, selection_mode="single-row",
                                  on_select="rerun", key=f"passport_table_{scope}_{query}")
            picked = result.selection.rows
            item = records[rows[picked[0] if picked and picked[0] < len(rows) else 0]["编号"]]
            body = item["decision_body"]
            dt = body["data_time"]
            risk = body.get("risk") or {}
            execution = item.get("execution") or {}
            st.subheader(item.get("replay_label") or f'{body["base"]} · {dt["anchor_date"]}')
            st.caption(f'{item["passport_id"]} · 历史组合权重 · AI 风险未记录')
            a, b, c = st.columns(3)
            a.metric("决策日", dt["anchor_date"])
            b.metric("传统风控", str(risk.get("risk_method") or "—"))
            c.metric("回测成交笔数", ui.value(execution.get("n_fills"), "{:g}"))
            original = risk.get("original_target") or {}
            adjusted = risk.get("final_target") or {}
            if original or adjusted:
                weight = pd.DataFrame({"原始权重": pd.Series(original, dtype=float),
                                       "最终权重": pd.Series(adjusted, dtype=float)}).fillna(0)
                st.dataframe(weight.style.format("{:.2%}"), width="stretch")
            for title, payload in (("数据来源与时点", dt), ("专家输入", body.get("experts")),
                                   ("融合分析", body.get("fusion")), ("风险调整", risk),
                                   ("后续执行", execution), ("复现检查", item.get("replay"))):
                with st.expander(title):
                    if payload:
                        st.json(payload, expanded=True)
                    else:
                        st.caption("此档案未记录该部分。")
        else:
            st.info("没有匹配的历史决策。")
