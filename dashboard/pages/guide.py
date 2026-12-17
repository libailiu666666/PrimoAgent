from pathlib import Path

import streamlit as st

guide = (Path(__file__).resolve().parents[1] / "使用指南.md").read_text(encoding="utf-8")
intro, *sections = guide.split("\n## ")
st.markdown(intro)
for index, section in enumerate(sections):
    heading, body = section.split("\n", 1)
    with st.expander(heading, expanded=index == 0):
        st.markdown(body.strip())
