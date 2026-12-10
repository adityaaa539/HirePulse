"""Plotly figure builders: DataFrame in, styled figure out.

No Streamlit and no database access here: each function is pure, so it can be unit
tested and reused. Every figure shares one dark theme (``_style``).

Colour roles (validated for colour-vision deficiency and contrast on the #0E1117 surface):
* ``SERIES`` blue: the primary measure. Single-series charts use only this hue.
* ``SERIES_MUTED`` darker blue: a context series behind the primary one (daily bars
  behind the moving average).
* ``NEGATIVE`` red: the negative pole of a diverging measure (salary premium < 0).
* ``SEQUENTIAL``: one hue, dark to light, for magnitude (heatmap). Low values recede
  into the surface.
"""

from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go

SURFACE = "#0E1117"
PANEL = "#161B26"
TEXT = "#E6E8EE"
TEXT_2 = "#9C9C9C"
GRID = "#232833"
AXIS = "#3A4150"
SERIES = "#338CED"
SERIES_MUTED = "#1757AC"
NEGATIVE = "#EB6263"
SEQUENTIAL = ["#0E3D7E", "#1B64BE", "#338CED", "#84B9F3", "#CCE3FD"]
FONT = 'system-ui, -apple-system, "Segoe UI", sans-serif'

_CONFIG = {"displayModeBar": False, "responsive": True}


def plotly_config() -> dict:
    return dict(_CONFIG)


def _style(fig: go.Figure, title: str, subtitle: str | None = None, height: int = 380) -> go.Figure:
    title_text = f"{title}<br><sup style='color:{TEXT_2}'>{subtitle}</sup>" if subtitle else title
    fig.update_layout(
        title={"text": title_text, "x": 0, "xanchor": "left", "font": {"size": 16, "color": TEXT}},
        height=height,
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font={"family": FONT, "color": TEXT_2, "size": 12},
        margin={"l": 12, "r": 24, "t": 88 if subtitle else 56, "b": 12},
        hoverlabel={"bgcolor": PANEL, "bordercolor": AXIS, "font": {"color": TEXT, "family": FONT}},
        legend={"orientation": "h", "yanchor": "bottom", "y": 1.01, "xanchor": "left", "x": 0,
                "font": {"color": TEXT_2}, "bgcolor": "rgba(0,0,0,0)"},
        bargap=0.25,
    )
    axis = {"gridcolor": GRID, "linecolor": AXIS, "zeroline": False, "automargin": True,
            "tickfont": {"color": TEXT_2}, "title_font": {"color": TEXT_2}, "ticklabelstandoff": 6}
    fig.update_xaxes(**axis)
    fig.update_yaxes(**axis)
    return fig


def empty_figure(message: str, height: int = 240) -> go.Figure:
    fig = go.Figure()
    fig.add_annotation(text=message, showarrow=False, font={"color": TEXT_2, "size": 14},
                       xref="paper", yref="paper", x=0.5, y=0.5)
    fig.update_xaxes(visible=False)
    fig.update_yaxes(visible=False)
    return _style(fig, "", height=height)


def usd(value: float | None) -> str:
    if value is None or pd.isna(value):
        return "—"
    return f"${value / 1000:,.0f}k"


# --------------------------------------------------------------------------- market pulse
def velocity_chart(df: pd.DataFrame, coverage_start: str | None = None) -> go.Figure:
    """Daily postings (context bars) with the 7-day moving average (primary line)."""
    if df.empty or df["jobs"].sum() == 0:
        return empty_figure("No postings in this window for the current filters")
    fig = go.Figure()
    fig.add_bar(
        x=df["day"], y=df["jobs"], name="Daily postings", marker={"color": SERIES_MUTED, "cornerradius": 3},
        hovertemplate="%{y:,} postings<extra></extra>",
    )
    fig.add_scatter(
        x=df["day"], y=df["ma7"], name="7-day average", mode="lines",
        line={"color": SERIES, "width": 2.5, "shape": "spline", "smoothing": 0.4},
        hovertemplate="%{y:,.1f} / day (7-day avg)<extra></extra>",
    )
    if coverage_start:
        cov = pd.Timestamp(coverage_start)
        if df["day"].min() < cov <= df["day"].max():
            fig.add_vline(x=cov, line={"color": AXIS, "width": 1})
            fig.add_annotation(
                x=cov, y=0.97, yref="paper", yanchor="top", xanchor="right", xshift=-6, showarrow=False,
                align="right", font={"color": TEXT_2, "size": 11}, bgcolor=SURFACE,
                text=("Data collection starts here.<br>Earlier days only include listings"
                      "<br>still open on that day."),
            )
    fig.update_layout(hovermode="x unified")
    fig.update_xaxes(showgrid=False, tickformat="%b %d", hoverformat="%a %b %d")
    fig.update_yaxes(rangemode="tozero")
    return _style(fig, "Hiring velocity",
                  "New postings per day (by posted date) and the trailing 7-day average")


def top_skills_chart(df: pd.DataFrame) -> go.Figure:
    """Ranked horizontal bars: share of filtered postings that ask for each skill."""
    if df.empty:
        return empty_figure("No skills detected for the current filters")
    d = df.sort_values(["pct_of_jobs", "skill_name"], ascending=[True, False])
    change = d["share_change_pts"].apply(
        lambda v: "n/a (history still building)" if pd.isna(v) else f"{v:+.1f} pts vs previous window"
    )
    fig = go.Figure(go.Bar(
        x=d["pct_of_jobs"], y=d["skill_name"], orientation="h",
        marker={"color": SERIES, "cornerradius": 4},
        customdata=list(zip(d["jobs"], d["category"], change, strict=True)),
        hovertemplate=("<b>%{y}</b> · %{customdata[1]}<br>%{x:.1f}% of postings "
                       "(%{customdata[0]:,} jobs)<br>%{customdata[2]}<extra></extra>"),
    ))
    fig.update_xaxes(ticksuffix="%", rangemode="tozero", title_text="Share of postings")
    fig.update_yaxes(showgrid=False, tickfont={"color": TEXT})
    return _style(fig, "Most requested skills", "% of filtered postings that mention each skill",
                  height=max(320, 26 * len(d) + 110))


# --------------------------------------------------------------------------- salaries & combos
def salary_box_chart(points: pd.DataFrame, by: str = "role") -> go.Figure:
    """One horizontal box per group, sorted by median; label carries the sample size."""
    if points.empty:
        return empty_figure("No USD salaries for the current filters")
    counts = points.groupby(by)["salary"].agg(["median", "size"])
    order = counts.sort_values("median").index.tolist()
    fig = go.Figure()
    for grp in order:
        vals = points.loc[points[by] == grp, "salary"]
        label = f"{grp}  (n={len(vals)})"
        fig.add_box(
            x=vals, name=label, orientation="h", boxpoints="outliers", showlegend=False,
            marker={"color": SERIES, "size": 6}, line={"color": SERIES, "width": 1.5},
            fillcolor="rgba(51,140,237,0.25)",
            hovertemplate=f"<b>{grp}</b><br>%{{x:$,.0f}}<extra></extra>",
        )
    fig.update_xaxes(tickprefix="$", tickformat="~s", title_text="Annual salary (midpoint of posted range)")
    fig.update_yaxes(showgrid=False, tickfont={"color": TEXT})
    title_by = "role" if by == "role" else "seniority"
    return _style(fig, f"Salary by {title_by}",
                  "USD postings only; groups with few salaried postings are noisy (see n)",
                  height=max(320, 38 * len(order) + 120))


def cooccurrence_heatmap(matrix: pd.DataFrame, metric_label: str = "Postings together") -> go.Figure:
    """Symmetric skill x skill matrix; the diagonal is blank (a skill with itself is not a pair)."""
    if matrix.empty:
        return empty_figure("Not enough skill data for co-occurrence")
    fmt = ",.0f" if metric_label == "Postings together" else ".2f"
    fig = go.Figure(go.Heatmap(
        z=matrix.values, x=matrix.columns, y=matrix.index,
        colorscale=[[i / (len(SEQUENTIAL) - 1), c] for i, c in enumerate(SEQUENTIAL)],
        xgap=2, ygap=2, hoverongaps=False,
        colorbar={"title": {"text": metric_label, "side": "right", "font": {"color": TEXT_2}},
                  "tickfont": {"color": TEXT_2}, "outlinewidth": 0, "thickness": 12},
        hovertemplate=f"<b>%{{y}} + %{{x}}</b><br>{metric_label}: %{{z:{fmt}}}<extra></extra>",
    ))
    fig.update_xaxes(showgrid=False, tickangle=-40, tickfont={"color": TEXT})
    fig.update_yaxes(showgrid=False, autorange="reversed", tickfont={"color": TEXT})
    return _style(fig, "Skills that appear together",
                  "Among the most requested skills in the window; hover a cell for the value",
                  height=max(420, 30 * len(matrix) + 160))


def partner_chart(pairs: pd.DataFrame, skill: str, limit: int = 10) -> go.Figure:
    """For one skill: the % of its postings that also ask for each other skill, P(B | A)."""
    as_a = pairs.loc[pairs.skill_a == skill, ["skill_b", "pct_of_a_with_b", "together"]]
    as_b = pairs.loc[pairs.skill_b == skill, ["skill_a", "pct_of_b_with_a", "together"]]
    as_a.columns = as_b.columns = ["partner", "share", "together"]
    d = pd.concat([as_a, as_b]).nlargest(limit, "share").sort_values("share")
    if d.empty:
        return empty_figure(f"No partner skills for {skill}")
    fig = go.Figure(go.Bar(
        x=d["share"] * 100, y=d["partner"], orientation="h", marker={"color": SERIES, "cornerradius": 4},
        customdata=d["together"],
        hovertemplate=f"%{{x:.0f}}% of {skill} postings also ask for <b>%{{y}}</b>"
                      "<br>(%{customdata:,} postings)<extra></extra>",
    ))
    fig.update_xaxes(ticksuffix="%", rangemode="tozero", title_text=f"Share of {skill} postings")
    fig.update_yaxes(showgrid=False, tickfont={"color": TEXT})
    return _style(fig, f"Skills most often paired with {skill}", height=max(300, 28 * len(d) + 110))


# --------------------------------------------------------------------------- skill gap
def roi_chart(roi: pd.DataFrame) -> go.Figure:
    """Missing skills ranked by jobs unlocked; falls back to demand when nothing unlocks alone."""
    if roi.empty:
        return empty_figure("No missing skills: you already cover this role's requirements")
    use_unlock = roi["jobs_unlocked"].sum() > 0
    col, axis_title, subtitle = (
        ("jobs_unlocked", "Additional matching postings",
         "Postings that this one skill would push over your match threshold")
        if use_unlock else
        ("demand_pct", "Share of role postings asking for it",
         "No single skill unlocks a posting yet, so skills are ranked by demand")
    )
    d = roi[roi["jobs_unlocked"] > 0] if use_unlock else roi
    d = d.sort_values(["roi_rank", "skill_name"], ascending=[False, True])
    premium = d["salary_premium"].apply(
        lambda v: "salary premium: not enough salaried postings" if pd.isna(v)
        else f"salary premium: {'+' if v >= 0 else '−'}{usd(abs(v))} median"
    )
    fig = go.Figure(go.Bar(
        x=d[col], y=d["skill_name"], orientation="h", marker={"color": SERIES, "cornerradius": 4},
        customdata=list(zip(d["jobs_unlocked"], d["match_pct_after"], d["demand_pct"], premium, strict=True)),
        hovertemplate=("<b>%{y}</b><br>+%{customdata[0]} matching postings → %{customdata[1]:.1f}% match"
                       "<br>asked for in %{customdata[2]:.0f}% of postings<br>%{customdata[3]}"
                       "<extra></extra>"),
    ))
    fig.update_xaxes(title_text=axis_title, rangemode="tozero",
                     ticksuffix="%" if col == "demand_pct" else "")
    fig.update_yaxes(showgrid=False, tickfont={"color": TEXT})
    return _style(fig, "Highest-ROI missing skills", subtitle, height=max(320, 28 * len(d) + 120))


def learning_path_chart(path: pd.DataFrame, current_pct: float | None) -> go.Figure:
    """Match % after learning each recommended skill in order (cumulative)."""
    if path.empty:
        return empty_figure("No learning path: no missing skills found")
    x = ["Now", *[f"+ {s}" for s in path["skill_name"]]]
    y = [current_pct or 0.0, *path["match_pct_after"].tolist()]
    fig = go.Figure(go.Scatter(
        x=x, y=y, mode="lines+markers", line={"color": SERIES, "width": 2.5},
        marker={"size": 9, "color": SERIES, "line": {"color": SURFACE, "width": 2}},
        hovertemplate="%{x}<br><b>%{y:.1f}%</b> of postings matched<extra></extra>",
    ))
    fig.add_annotation(x=x[-1], y=y[-1], text=f"{y[-1]:.0f}%", showarrow=False, yshift=16,
                       font={"color": TEXT, "size": 13})
    fig.update_yaxes(ticksuffix="%", rangemode="tozero", title_text="Postings matched")
    fig.update_xaxes(showgrid=False, tickfont={"color": TEXT})
    return _style(fig, "Suggested learning path",
                  "Each step adds the next best skill and re-scores every posting", height=340)
