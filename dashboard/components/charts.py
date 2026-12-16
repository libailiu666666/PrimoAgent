import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import streamlit as st

BLUE = "#285fc4"
GREEN = "#168260"
RED = "#c64e53"
INDIGO = "#6b54bf"
PALETTE = [BLUE, INDIGO, GREEN]


def display(fig, *, height=335, key=None):
    fig.update_layout(
        height=height, margin=dict(l=12, r=20, t=20, b=12),
        template="plotly_white", hovermode="x unified", paper_bgcolor="rgba(0,0,0,0)",
        font=dict(family="Segoe UI, Microsoft YaHei, sans-serif", color="#405373", size=11),
        legend=dict(orientation="h", y=1.02, yanchor="bottom", font=dict(size=10)),
    )
    fig.update_xaxes(gridcolor="#eef2f8")
    fig.update_yaxes(gridcolor="#eef2f8")
    st.plotly_chart(fig, width="stretch", config={"displaylogo": False}, key=key)


def price_chart(frame, marks):
    if frame.empty or "close" not in frame:
        st.info("当前没有可绘制的行情。")
        return
    f = frame.tail(95)
    adjusted = all(k in f for k in ("adjOpen", "adjHigh", "adjLow", "adjClose"))
    o, h, l, c = ("adjOpen", "adjHigh", "adjLow", "adjClose") if adjusted else ("open", "high", "low", "close")
    studies = [(name, col) for name, col in (("成交量", "volume"), ("MACD", "macd"), ("RSI", "rsi"))
               if col in f and f[col].notna().any()]
    fig = make_subplots(rows=1 + len(studies), cols=1, shared_xaxes=True, vertical_spacing=.045,
                        row_heights=[.58] + [.14] * len(studies))
    if all(k in f for k in (o, h, l)) and f[[o, h, l, c]].notna().all(axis=None):
        fig.add_trace(go.Candlestick(x=f["date"], open=f[o], high=f[h], low=f[l], close=f[c],
                                     name="K 线", increasing_line_color=GREEN, decreasing_line_color=RED), row=1, col=1)
    else:
        fig.add_trace(go.Scatter(x=f["date"], y=f[c], name="收盘价", line=dict(color=BLUE)), row=1, col=1)
    for col, label, color in (("sma20", "SMA20", "#c17727"), ("sma50", "SMA50", INDIGO)):
        if col in f:
            fig.add_trace(go.Scatter(x=f["date"], y=f[col], name=label, line=dict(color=color, width=1.4)), row=1, col=1)
    if not marks.empty and "trading_signal" in marks:
        joined = f[["date", c]].merge(marks[["date", "trading_signal"]], on="date")
        for signal, marker, color in [("BUY", "triangle-up", GREEN), ("SELL", "triangle-down", RED)]:
            selected = joined[joined["trading_signal"] == signal]
            if not selected.empty:
                fig.add_trace(go.Scatter(x=selected["date"], y=selected[c], name=signal,
                                         mode="markers", marker=dict(symbol=marker, color=color, size=8)), row=1, col=1)
    for row, (label, col) in enumerate(studies, 2):
        if col == "volume":
            fig.add_trace(go.Bar(x=f["date"], y=f[col], name=label, marker_color="#8ba9d7", showlegend=False), row=row, col=1)
        else:
            fig.add_trace(go.Scatter(x=f["date"], y=f[col], name=label, line=dict(color=BLUE), showlegend=False), row=row, col=1)
        if col == "macd" and "macd_signal" in f:
            fig.add_trace(go.Scatter(x=f["date"], y=f["macd_signal"], name="信号线",
                                     line=dict(color="#c17727"), showlegend=False), row=row, col=1)
        if col == "rsi":
            for threshold in (30, 70):
                fig.add_hline(y=threshold, row=row, col=1, line_dash="dot", line_color="#8192ad")
        fig.update_yaxes(title_text=label, row=row, col=1)
    fig.update_xaxes(rangeslider_visible=False, rangebreaks=[dict(bounds=["sat", "mon"])])
    display(fig, height=475 if studies else 340, key="trading_chart")
    if adjusted:
        st.caption("K 线与指标采用复权行情，顶部价格为原始收盘。买卖点来自旧版历史信号。")


def performance(series, field, event_date=None):
    fig = go.Figure()
    for i, arm in enumerate(series):
        points = arm["points"]
        if not {"date", field}.issubset(points.columns):
            continue
        fig.add_scatter(x=points["date"], y=points[field], name=arm["label"],
                        line=dict(color=PALETTE[i % len(PALETTE)], width=2.2))
    if event_date:
        fig.add_shape(type="line", x0=event_date, x1=event_date, y0=0, y1=1, xref="x", yref="paper",
                      line=dict(color="#c45337", dash="dot", width=2))
    if field == "drawdown":
        fig.update_yaxes(tickformat=".0%")
    display(fig, key=f"performance_{field}")


def bars(series, *, horizontal=False, percent=False, key=None):
    fig = go.Figure()
    if horizontal:
        fig.add_bar(y=series.index, x=series.values, orientation="h", marker_color=BLUE)
        fig.update_xaxes(tickformat=".0%" if percent else None)
    else:
        fig.add_bar(x=series.index, y=series.values, marker_color=BLUE)
        fig.update_yaxes(tickformat=".0%" if percent else None)
    display(fig, height=260, key=key)
