from datetime import datetime, timezone
from html import escape
from pathlib import Path
from urllib.parse import urlparse

import pandas as pd
import streamlit as st

from dashboard.services.api import RISK


def styles():
    css = (Path(__file__).resolve().parents[1] / "assets/style.css").read_text(encoding="utf-8")
    st.markdown(f"<style>{css}</style>", unsafe_allow_html=True)


def heading(title, subtitle, badge):
    st.markdown(
        f'<div class="page-heading"><div><h1>{escape(title)}</h1><p>{escape(subtitle)}</p></div>'
        f'<div class="source-chip">{escape(badge)}</div></div>',
        unsafe_allow_html=True,
    )


def value(raw, pattern="{}"):
    return "—" if raw is None or pd.isna(raw) else pattern.format(raw)


def risk_label(level):
    return RISK.get(level, level or "未知")


def risk_badge(level):
    tone = level if level in RISK else "unknown"
    return f'<span class="risk-badge risk-{tone}">{escape(risk_label(level))}</span>'


def link(url, label="打开原始来源"):
    if isinstance(url, str) and urlparse(url).scheme in {"http", "https"}:
        st.link_button(label, url)


def source():
    return st.session_state.get("data_source", "local")


def result_message(result):
    if result.get("message"):
        st.info(result["message"])


def record(result):
    records = st.session_state.setdefault("decisions", {})
    result.setdefault("requested_at", datetime.now(timezone.utc).isoformat(timespec="seconds"))
    records[result["decision_id"]] = result
    st.session_state["audit_selection"] = result["decision_id"]


def present(values):
    return {k: v for k, v in values.items() if v is not None and v != ""}


def details(values):
    for key, raw in present(values).items():
        if isinstance(raw, (list, dict)):
            st.markdown(f"**{key}**")
            if isinstance(raw, list) and all(isinstance(item, str) for item in raw):
                for line in raw:
                    st.text(line)
            else:
                st.json(raw, expanded=False)
        else:
            st.text(f"{key}　{raw}")
