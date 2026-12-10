"""Small UI helpers shared by the tabs."""

from __future__ import annotations

import plotly.graph_objects as go
import streamlit as st

from app import charts


def plot(fig: go.Figure, key: str | None = None) -> None:
    # theme=None: keep the figure's own validated dark styling instead of Streamlit's override
    st.plotly_chart(fig, theme=None, config=charts.plotly_config(), key=key)
