from pathlib import Path
import sys

import streamlit as st

REPOSITORY = Path(__file__).resolve().parents[1]
if str(REPOSITORY) not in sys.path:
    sys.path.insert(0, str(REPOSITORY))

from dashboard.components import ui
from dashboard.services import api

logo = str(Path(__file__).resolve().parent / "assets" / "finsentinel.png")
st.set_page_config(page_title="FinSentinel · Multi-Agent Financial Risk Intelligence", page_icon=logo,
                   layout="wide", initial_sidebar_state="expanded")
ui.styles()

pages = [
    st.Page("pages/trading.py", title="智能交易决策", icon=":material/candlestick_chart:", default=True),
    st.Page("pages/ai_safety.py", title="AI 安全风险中心", icon=":material/shield:"),
    st.Page("pages/backtest.py", title="策略回测分析", icon=":material/monitoring:"),
    st.Page("pages/audit.py", title="决策审计", icon=":material/fact_check:"),
    st.Page("pages/guide.py", title="使用指南", icon=":material/menu_book:"),
]
page = st.navigation(pages, position="hidden")
with st.sidebar:
    with st.container(horizontal=True, vertical_alignment="center", key="brand"):
        st.image(logo, width=44)
        st.markdown('<div class="brand"><b>FinSentinel</b><small>Risk Intelligence</small></div>',
                    unsafe_allow_html=True, width="content")
    st.markdown('<div class="nav-caption">工作区</div>', unsafe_allow_html=True)
    for entry in pages:
        st.page_link(entry)
    st.divider()
    choices = ["local", "live"] if api.live_available() else ["local"]
    st.selectbox("数据连接", choices, format_func={"local": "本地交付数据", "live": "联调接口"}.get, key="data_source")
    st.caption("第一次使用？打开「使用指南」，跟着 META 案例试一次。")
    st.caption("研究和答辩演示 · 美股日频")
page.run()
