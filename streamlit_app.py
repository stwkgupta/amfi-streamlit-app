# =============================================================================
#  ABSL COMPETITIVE SALES DASHBOARD  —  streamlit_app.py
# =============================================================================
#  Reads three aggregate parquet files + metadata.json from a PUBLIC GitHub
#  data repository (raw.githubusercontent.com). No Google Drive, no gdown,
#  no service-account JSON, no authentication of any kind.
#
#  >>> THE ONLY LINE YOU EVER NEED TO CHANGE AFTER FIRST SETUP IS THIS ONE: <<<
#      GITHUB_RAW_BASE   (set it to YOUR_USERNAME / amfi-dashboard-data)
#
#  Data contract (must match what colab_data_pipeline.ipynb publishes):
#    data/category_month.parquet  -> DAILY rows, current FY
#        columns: Date, Fund_Category, ABSL_NS, Industry_NS
#    data/amc_month.parquet       -> DAILY rows, current FY, PER FUND CATEGORY
#        columns: Date, AMC, Fund_Category, Net_Sales, AUM_Weight,
#                 Return_1Y, Return_3Y, Return_5Y
#        (AMFI's real API has no 2-year return field — 1Y/3Y/5Y/10Y only.
#         AUM_Weight = that AMC's total AUM within that category that day;
#         used to recombine per-category returns into a multi-category
#         weighted average when the user selects more than one category.)
#    data/trend_month.parquet     -> MONTHLY rows, full history, PER FUND CATEGORY
#        columns: Month, Month_Label, Fund_Category, ABSL_NS, Industry_NS
#    metadata.json                -> {last_updated, source, records}
#
#  NOTE ON GRANULARITY: the two "*_month" files actually carry DAILY rows for
#  the current financial year. They keep the "_month" filename only to match
#  the agreed file list, but day-level rows are REQUIRED so the WTD / MTD /
#  FTD / YTD period filters can be computed correctly. trend_month is the only
#  genuinely monthly file. (See the notebook's Publish cell for the rationale.)
# =============================================================================

import io
import json
import datetime as dt

import requests
import pandas as pd
import streamlit as st
import plotly.graph_objects as go
from plotly.subplots import make_subplots

# -----------------------------------------------------------------------------
#  CONFIG  — edit GITHUB_RAW_BASE once, then never touch it again
# -----------------------------------------------------------------------------
GITHUB_RAW_BASE = "https://raw.githubusercontent.com/stwkgupta/amfi-dashboard-data/main/"

# Table 3 starts here per the manager's explicit instruction (data exists back to
# Mar'20, but the ABSL trend view begins Apr'25). Change in one place if needed.
TREND_START_MONTH = "2025-04"          # format: YYYY-MM

# The 8 ABSL-focused categories. Inside this app "Industry" ALWAYS means the
# industry total *within these 8 categories*, never the whole Indian MF industry.
FOCUSED_CATEGORIES = [
    "Flexi Cap", "Large Cap", "Small Cap", "Quant",
    "Conglomerate", "Multi Asset Allocation", "Balanced Advantage", "Arbitrage",
]

# -----------------------------------------------------------------------------
#  BRAND PALETTE (sampled from the reference Power BI screenshots, Part F)
# -----------------------------------------------------------------------------
MAROON   = "#A6192E"   # header bars + every ABSL data series
GOLD     = "#D4AC0D"   # sub-header / column-header rows + industry series
GREY     = "#9E9E9E"   # neutral competitor / industry bars
DARKTEXT = "#1A1A1A"
ABSL_ROW = "#FCE9EC"   # soft light-red tint for ABSL's own table row

st.set_page_config(page_title="ABSL Competitive Sales", layout="wide",
                   page_icon="📊")

# -----------------------------------------------------------------------------
#  CSS injection — Streamlit defaults to blue; override to the ABSL house style
# -----------------------------------------------------------------------------
st.markdown(f"""
<style>
  .block-container {{ padding-top: 1.2rem; }}
  /* Maroon header bar with white bold text */
  .absl-header {{
      background:{MAROON}; color:#FFFFFF; padding:14px 22px; border-radius:6px;
      display:flex; justify-content:space-between; align-items:center;
      font-weight:700; letter-spacing:.3px;
  }}
  .absl-wordmark {{ font-size:20px; font-weight:800; }}
  .absl-wordmark small {{ font-weight:500; opacity:.85; font-size:12px; display:block; }}
  .absl-updated {{ font-size:13px; font-weight:600; opacity:.95; }}
  /* Section title bars (maroon) */
  .absl-section {{
      background:{MAROON}; color:#fff; padding:8px 16px; border-radius:4px;
      font-weight:700; margin:18px 0 8px 0;
  }}
  /* Branded HTML tables */
  table.absl {{ border-collapse:collapse; width:100%; font-size:14px; }}
  table.absl th {{
      background:{GOLD}; color:{DARKTEXT}; font-weight:700;
      padding:8px 10px; border:1px solid #d9d9d9; text-align:right;
  }}
  table.absl th:first-child {{ text-align:left; }}
  table.absl td {{
      background:#fff; color:{DARKTEXT}; padding:7px 10px;
      border:1px solid #e6e6e6; text-align:right;
  }}
  table.absl td:first-child {{ text-align:left; font-weight:600; }}
  table.absl tr.absl-hl td {{ background:{ABSL_ROW}; font-weight:700; }}
  /* Filter panel accents */
  section[data-testid="stSidebar"] {{ background:#F4F4F4; }}
  div[role="radiogroup"] label {{ font-weight:600; }}
  /* Page switcher: push it toward the vertical middle of the sidebar */
  .page-switch-spacer {{ height:32vh; }}
  .page-switch-label {{ font-weight:700; color:{MAROON}; margin-bottom:6px; }}
  /* Horizontal top filter bar (mirrors the reference Power BI banded filters) */
  .filterbar {{
      background:#FBF6E3; border:1px solid {GOLD}; border-radius:6px;
      padding:14px 16px 4px 16px; margin:4px 0 16px 0;
  }}
  .filterbar-label {{
      background:{MAROON}; color:#fff; font-weight:700; font-size:11px;
      letter-spacing:.4px; padding:3px 9px; border-radius:4px;
      display:inline-block; margin-bottom:4px; text-transform:uppercase;
  }}
</style>
""", unsafe_allow_html=True)


# -----------------------------------------------------------------------------
#  DATA LOADING  — cached at most once per hour (ttl=3600), not per filter click
# -----------------------------------------------------------------------------
@st.cache_data(ttl=3600)
def load_data():
    def _parquet(path):
        # read_parquet over a raw URL is sometimes flaky on Streamlit Cloud;
        # fetch bytes explicitly then hand a buffer to pandas (robust).
        r = requests.get(GITHUB_RAW_BASE + path, timeout=30)
        r.raise_for_status()
        return pd.read_parquet(io.BytesIO(r.content))

    df_category = _parquet("data/category_month.parquet")
    df_amc      = _parquet("data/amc_month.parquet")
    df_trend    = _parquet("data/trend_month.parquet")

    meta_r = requests.get(GITHUB_RAW_BASE + "metadata.json", timeout=30)
    meta_r.raise_for_status()
    meta = meta_r.json()

    df_category["Date"] = pd.to_datetime(df_category["Date"])
    df_amc["Date"]      = pd.to_datetime(df_amc["Date"])
    return df_category, df_amc, df_trend, meta


# -----------------------------------------------------------------------------
#  HELPERS
# -----------------------------------------------------------------------------
def is_absl(name: str) -> bool:
    """Identify the ABSL (Aditya Birla Sun Life) AMC by name."""
    n = str(name).lower()
    return ("aditya birla" in n) or ("birla sun life" in n) or n.strip() == "absl"


def fmt_cr(x) -> str:
    if pd.isna(x):
        return "—"
    return f"{x:,.1f}"


def fmt_pct(x) -> str:
    if pd.isna(x):
        return "—"
    return f"{x:,.1f}%"


def period_window(latest: pd.Timestamp, period: str,
                  sel_month: pd.Period = None, sel_year: int = None,
                  custom_range=None):
    """Return (start_date, end_date) for the chosen period filter.
    end is always the latest available date, EXCEPT for Specific Month /
    Specific Year / Custom Range, where end is the natural end of that
    window capped at the latest available date."""
    latest = pd.Timestamp(latest).normalize()
    if period in ("FTD", "MTD"):
        # NOTE: FTD as specified ('first day of current month -> latest') is
        # IDENTICAL to MTD. Flagged to the user — kept literal for now.
        start, end = latest.replace(day=1), latest
    elif period == "WTD":
        start, end = latest - pd.Timedelta(days=latest.weekday()), latest   # Monday this week
    elif period == "YTD":
        # Indian financial year starts 1 April.
        fy_year = latest.year if latest.month >= 4 else latest.year - 1
        start, end = pd.Timestamp(fy_year, 4, 1), latest
    elif period == "Specific Month":
        start = sel_month.start_time
        end = min(sel_month.end_time.normalize(), latest)
    elif period == "Specific Year":
        start = pd.Timestamp(sel_year, 1, 1)
        end = min(pd.Timestamp(sel_year, 12, 31), latest)
    elif period == "Custom Range":
        start, end = pd.Timestamp(custom_range[0]), min(pd.Timestamp(custom_range[1]), latest)
    else:
        start, end = latest.replace(day=1), latest
    return start, end


def branded_table(df: pd.DataFrame, highlight_mask=None) -> str:
    """Render a DataFrame as a gold-header / ABSL-highlighted HTML table."""
    cols = list(df.columns)
    head = "".join(f"<th>{c}</th>" for c in cols)
    rows_html = []
    hl = highlight_mask if highlight_mask is not None else [False] * len(df)
    for (_, row), hi in zip(df.iterrows(), hl):
        cls = " class='absl-hl'" if hi else ""
        cells = "".join(f"<td>{row[c]}</td>" for c in cols)
        rows_html.append(f"<tr{cls}>{cells}</tr>")
    return (f"<table class='absl'><thead><tr>{head}</tr></thead>"
            f"<tbody>{''.join(rows_html)}</tbody></table>")


# -----------------------------------------------------------------------------
#  LOAD
# -----------------------------------------------------------------------------
try:
    df_category, df_amc, df_trend, meta = load_data()
except Exception as e:
    st.error(
        "Could not load data from GitHub. Check that `GITHUB_RAW_BASE` points "
        "to your **public** `amfi-dashboard-data` repo and that the pipeline "
        f"has published the files.\n\nDetails: {e}"
    )
    st.stop()

last_updated = meta.get("last_updated", "unknown")

# -----------------------------------------------------------------------------
#  HEADER
# -----------------------------------------------------------------------------
st.markdown(f"""
<div class="absl-header">
  <div class="absl-wordmark">ADITYA BIRLA CAPITAL
      <small>Asset Management — Competitive Sales (Net Sales)</small></div>
  <div class="absl-updated">Last Updated: {last_updated} IST</div>
</div>
""", unsafe_allow_html=True)

# -----------------------------------------------------------------------------
#  SHARED RENDERER — Tables 1/2/3 + Charts 1/2/3.
#  *** UNCHANGED LOGIC *** — only wrapped in a function so both pages below
#  can call the exact same chart-building code with whatever date window and
#  category selection that page's own filter bar produced.
# -----------------------------------------------------------------------------
def render_dashboard(win_start, win_end, fund_categories_sel, period_label, focused_only):

    if not focused_only:
        st.info("ℹ️ The published aggregates only cover the 8 focused categories "
                "(by design, to keep the data repo small and the dashboard fast), "
                "so 'Focused Funds only = off' shows the same universe.")

    cat_win = df_category[(df_category["Date"] >= win_start) &
                          (df_category["Date"] <= win_end) &
                          (df_category["Fund_Category"].isin(fund_categories_sel))]
    amc_win = df_amc[(df_amc["Date"] >= win_start) &
                     (df_amc["Date"] <= win_end) &
                     (df_amc["Fund_Category"].isin(fund_categories_sel))]

    st.caption(f"Showing **{period_label}**: {win_start.date()} → {win_end.date()}")

    # =========================================================================
    #  TABLE 1 + CHART 1 — Focused Funds Sales vs Industry
    # =========================================================================
    st.markdown("<div class='absl-section'>1 — Focused Funds: ABSL vs Industry</div>",
                unsafe_allow_html=True)

    t1 = (cat_win.groupby("Fund_Category", as_index=False)
                 .agg(ABSL_NS=("ABSL_NS", "sum"),
                      Industry_NS=("Industry_NS", "sum")))
    # Keep the canonical ordering of the 8 focused categories
    order = {c: i for i, c in enumerate(FOCUSED_CATEGORIES)}
    t1["__o"] = t1["Fund_Category"].map(order).fillna(99)
    t1 = t1.sort_values("__o").drop(columns="__o").reset_index(drop=True)

    # Market share preserves sign: ABSL_NS / Industry_NS * 100 (no abs()).
    t1["NS_Market_Share_%"] = t1.apply(
        lambda r: (r["ABSL_NS"] / r["Industry_NS"] * 100)
        if r["Industry_NS"] not in (0, None) and not pd.isna(r["Industry_NS"])
        else float("nan"), axis=1)

    col_a, col_b = st.columns([1, 1])
    with col_a:
        disp1 = t1.copy()
        disp1["ABSL_NS"] = disp1["ABSL_NS"].map(fmt_cr)
        disp1["Industry_NS"] = disp1["Industry_NS"].map(fmt_cr)
        disp1["NS_Market_Share_%"] = disp1["NS_Market_Share_%"].map(fmt_pct)
        disp1.columns = ["Fund Category", "ABSL_NS", "Industry_NS", "NS_Market_Share_%"]
        st.markdown(branded_table(disp1), unsafe_allow_html=True)

    with col_b:
        fig1 = go.Figure()
        fig1.add_bar(x=t1["Fund_Category"], y=t1["ABSL_NS"], name="ABSL",
                     marker_color=MAROON,
                     text=[fmt_pct(v) for v in t1["NS_Market_Share_%"]],
                     textposition="outside")
        fig1.add_bar(x=t1["Fund_Category"], y=t1["Industry_NS"], name="Industry",
                     marker_color=GOLD)
        fig1.update_layout(barmode="group", height=380, template="simple_white",
                           margin=dict(t=30, b=40, l=10, r=10),
                           legend=dict(orientation="h", y=1.12),
                           yaxis_title="Net Sales (₹ Cr)")
        fig1.update_xaxes(tickangle=-30)
        st.plotly_chart(fig1, use_container_width=True)
    st.caption("Data labels above the ABSL bars show NS Market Share % "
               "(sign preserved).")

    # =========================================================================
    #  TABLE 2 + CHART 2 — Top 20 AMC-wise Net Sales with Returns
    # =========================================================================
    st.markdown("<div class='absl-section'>2 — Top 20 AMCs by Net Sales (with returns)"
                "</div>", unsafe_allow_html=True)

    amc_ns = amc_win.groupby("AMC", as_index=False).agg(Net_Sales=("Net_Sales", "sum"))

    # Returns are point-in-time snapshots, not flows, so we take the LATEST
    # available per-(AMC, Fund_Category) value within the selected categories,
    # then recombine across those categories using AUM_Weight (a weighted-mean-
    # of-weighted-means) — a plain average would be wrong since e.g. a large
    # Large Cap book and a tiny Arbitrage book shouldn't count equally.
    latest_amc_cat = (df_amc[df_amc["Fund_Category"].isin(fund_categories_sel)]
                      .sort_values("Date")
                      .groupby(["AMC", "Fund_Category"], as_index=False)
                      .last())

    def _combine_returns(sub):
        out = {}
        for col in ["Return_1Y", "Return_3Y", "Return_5Y"]:
            w, v = sub["AUM_Weight"], sub[col]
            mask = v.notna() & w.notna() & (w > 0)
            out[col] = (v[mask] * w[mask]).sum() / w[mask].sum() if mask.sum() else float("nan")
        return pd.Series(out)

    ret = (latest_amc_cat.groupby("AMC")
                          .apply(_combine_returns)
                          .reset_index())
    amc_ns = amc_ns.merge(ret, on="AMC", how="left")

    # Rank by ABSOLUTE net sales, descending.
    amc_ns["__abs"] = amc_ns["Net_Sales"].abs()
    amc_ns = amc_ns.sort_values("__abs", ascending=False).reset_index(drop=True)
    amc_ns["Rank"] = amc_ns.index + 1

    top20 = amc_ns.head(20).copy()
    absl_rows = amc_ns[amc_ns["AMC"].map(is_absl)]
    # ABSL must always appear — append at the bottom with its true rank if outside top 20
    if not absl_rows.empty and absl_rows.iloc[0]["Rank"] > 20:
        top20 = pd.concat([top20, absl_rows.head(1)], ignore_index=True)

    t2 = top20[["Rank", "AMC", "Net_Sales", "Return_1Y", "Return_3Y", "Return_5Y"]]

    col_c, col_d = st.columns([1, 1])
    with col_c:
        disp2 = t2.copy()
        disp2["Net_Sales"] = disp2["Net_Sales"].map(fmt_cr)
        for c in ["Return_1Y", "Return_3Y", "Return_5Y"]:
            disp2[c] = disp2[c].map(fmt_pct)
        disp2.columns = ["Rank", "AMC Name", "Net_Sales",
                         "Return_1Y", "Return_3Y", "Return_5Y"]
        hl_mask = list(t2["AMC"].map(is_absl))
        st.markdown(branded_table(disp2, highlight_mask=hl_mask),
                    unsafe_allow_html=True)

    with col_d:
        chart2 = t2.sort_values("Net_Sales", ascending=True)   # asc -> largest on top
        colors = [MAROON if is_absl(a) else GREY for a in chart2["AMC"]]
        fig2 = go.Figure(go.Bar(
            x=chart2["Net_Sales"], y=chart2["AMC"], orientation="h",
            marker_color=colors))
        fig2.update_layout(height=520, template="simple_white",
                           margin=dict(t=20, b=40, l=10, r=10),
                           xaxis_title="Net Sales (₹ Cr)")
        st.plotly_chart(fig2, use_container_width=True)
    st.caption("Returns are AMC-level **asset-weighted** averages of scheme 1Y/3Y/5Y "
               "returns across the focused categories. ABSL row highlighted.")

    # =========================================================================
    #  TABLE 3 + CHART 3 — ABSL Net Sales Trend (monthly, from Apr'25)
    # =========================================================================
    st.markdown("<div class='absl-section'>3 — ABSL Net Sales Trend (monthly)</div>",
                unsafe_allow_html=True)

    tr_cat = df_trend[(df_trend["Month"] >= TREND_START_MONTH) &
                      (df_trend["Fund_Category"].isin(fund_categories_sel))]
    # ABSL_NS / Industry_NS are flow values -> safe to sum across selected categories.
    tr = (tr_cat.groupby(["Month", "Month_Label"], as_index=False)
                .agg(ABSL_NS=("ABSL_NS", "sum"), Industry_NS=("Industry_NS", "sum")))
    tr = tr.sort_values("Month")                       # chronological (for the chart)
    tr["NS_Market_Share_%"] = tr.apply(
        lambda r: (r["ABSL_NS"] / r["Industry_NS"] * 100)
        if r["Industry_NS"] not in (0, None) and not pd.isna(r["Industry_NS"])
        else float("nan"), axis=1)

    col_e, col_f = st.columns([1, 1])
    with col_e:
        disp3 = tr.sort_values("Month", ascending=False).copy()   # most recent first
        disp3 = disp3[["Month_Label", "ABSL_NS", "Industry_NS"]]
        disp3["ABSL_NS"] = disp3["ABSL_NS"].map(fmt_cr)
        disp3["Industry_NS"] = disp3["Industry_NS"].map(fmt_cr)
        disp3.columns = ["Month", "ABSL_NS", "Industry_NS"]
        st.markdown(branded_table(disp3), unsafe_allow_html=True)

    with col_f:
        # True secondary-axis combo chart: bars = ABSL_NS, line = Market Share %.
        fig3 = make_subplots(specs=[[{"secondary_y": True}]])
        fig3.add_trace(go.Bar(x=tr["Month_Label"], y=tr["ABSL_NS"],
                              name="ABSL_NS", marker_color=MAROON),
                       secondary_y=False)
        fig3.add_trace(go.Scatter(x=tr["Month_Label"], y=tr["NS_Market_Share_%"],
                                  name="NS Market Share %", mode="lines+markers",
                                  line=dict(color=GOLD, width=3)),
                       secondary_y=True)
        fig3.update_layout(height=400, template="simple_white",
                           margin=dict(t=30, b=40, l=10, r=10),
                           legend=dict(orientation="h", y=1.15))
        fig3.update_yaxes(title_text="ABSL Net Sales (₹ Cr)", secondary_y=False)
        fig3.update_yaxes(title_text="Market Share %", secondary_y=True)
        fig3.update_xaxes(title_text="Month")           # chronological, never alpha
        st.plotly_chart(fig3, use_container_width=True)
    st.caption(f"Trend starts {TREND_START_MONTH} per the manager's instruction "
               "(full data exists back to Mar'20). Bars = ABSL Net Sales (primary "
               "axis); line = Market Share % (secondary axis).")


# -----------------------------------------------------------------------------
#  PAGE 1 — Quick View: single Period dropdown (FTD / WTD / MTD / YTD)
# -----------------------------------------------------------------------------
def page_quick_view():
    st.markdown('<div class="filterbar">', unsafe_allow_html=True)
    c1, c2, c3 = st.columns([1, 2.4, 1])
    with c1:
        st.markdown('<div class="filterbar-label">Period</div>', unsafe_allow_html=True)
        period = st.selectbox(
            "Period", ["FTD", "WTD", "MTD", "YTD"], index=2,
            label_visibility="collapsed",
            help="FTD & MTD are currently identical by definition "
                 "(first day of month → latest). Flagged for review.")
    with c2:
        st.markdown('<div class="filterbar-label">Fund Category</div>', unsafe_allow_html=True)
        fund_categories_sel = st.multiselect(
            "Fund Category", FOCUSED_CATEGORIES, default=FOCUSED_CATEGORIES,
            label_visibility="collapsed",
            help="Net Sales are summed across selected categories; AMC-level "
                 "returns (Table 2) are recombined as an AUM-weighted average "
                 "across the selected categories.")
    with c3:
        st.markdown('<div class="filterbar-label">Focused Funds</div>', unsafe_allow_html=True)
        focused_only = st.toggle("Focused Funds only", value=True,
                                 label_visibility="collapsed")
    st.markdown('</div>', unsafe_allow_html=True)

    latest_date = df_category["Date"].max()
    win_start, win_end = period_window(latest_date, period)
    render_dashboard(win_start, win_end, fund_categories_sel, period, focused_only)


# -----------------------------------------------------------------------------
#  PAGE 2 — Custom Analysis: Specific Month / Specific Year / Custom Range
# -----------------------------------------------------------------------------
def page_custom_view():
    st.markdown('<div class="filterbar">', unsafe_allow_html=True)
    c1, c2, c3, c4 = st.columns([1.1, 1.6, 2, 1])

    with c1:
        st.markdown('<div class="filterbar-label">Filter Type</div>', unsafe_allow_html=True)
        filter_type = st.selectbox(
            "Filter Type", ["Specific Month", "Specific Year", "Custom Range"],
            label_visibility="collapsed")

    sel_month, sel_year, custom_range = None, None, None
    with c2:
        if filter_type == "Specific Month":
            st.markdown('<div class="filterbar-label">Month</div>', unsafe_allow_html=True)
            months_avail = sorted(df_category["Date"].dt.to_period("M").unique(),
                                  reverse=True)
            sel_month = st.selectbox(
                "Month", months_avail, format_func=lambda p: p.strftime("%b'%y"),
                label_visibility="collapsed")
        elif filter_type == "Specific Year":
            st.markdown('<div class="filterbar-label">Year</div>', unsafe_allow_html=True)
            years_avail = sorted(df_category["Date"].dt.year.unique(), reverse=True)
            sel_year = st.selectbox("Year", years_avail, label_visibility="collapsed")
            if len(years_avail) == 1:
                st.caption(f"Only **{years_avail[0]}** is available — Table 1/2 are "
                           "published as *current financial year only* by design, "
                           "to keep the data repo small. Table 3 already covers "
                           "full history across all years regardless of this filter.")
        elif filter_type == "Custom Range":
            st.markdown('<div class="filterbar-label">Date Range</div>', unsafe_allow_html=True)
            latest_for_default = df_category["Date"].max()
            custom_range = st.date_input(
                "Date range",
                value=(latest_for_default - pd.Timedelta(days=30), latest_for_default),
                max_value=latest_for_default.date(),
                label_visibility="collapsed")
            if not isinstance(custom_range, (tuple, list)) or len(custom_range) != 2:
                st.warning("Pick both a start and end date to apply this filter.")
                custom_range = (latest_for_default - pd.Timedelta(days=30), latest_for_default)

    with c3:
        st.markdown('<div class="filterbar-label">Fund Category</div>', unsafe_allow_html=True)
        fund_categories_sel = st.multiselect(
            "Fund Category", FOCUSED_CATEGORIES, default=FOCUSED_CATEGORIES,
            label_visibility="collapsed",
            help="Net Sales are summed across selected categories; AMC-level "
                 "returns (Table 2) are recombined as an AUM-weighted average "
                 "across the selected categories.")
    with c4:
        st.markdown('<div class="filterbar-label">Focused Funds</div>', unsafe_allow_html=True)
        focused_only = st.toggle("Focused Funds only", value=True,
                                 label_visibility="collapsed")
    st.markdown('</div>', unsafe_allow_html=True)

    latest_date = df_category["Date"].max()
    win_start, win_end = period_window(latest_date, filter_type,
                                       sel_month=sel_month, sel_year=sel_year,
                                       custom_range=custom_range)

    if filter_type == "Specific Month":
        period_label = sel_month.strftime("%b'%y")
    elif filter_type == "Specific Year":
        period_label = str(sel_year)
    else:
        period_label = "Custom Range"

    render_dashboard(win_start, win_end, fund_categories_sel, period_label, focused_only)


# -----------------------------------------------------------------------------
#  PAGE SWITCHER — the only thing in the sidebar now ("page changer", left)
# -----------------------------------------------------------------------------
with st.sidebar:
    st.markdown('<div class="page-switch-spacer"></div>', unsafe_allow_html=True)
    st.markdown('<div class="page-switch-label">View</div>', unsafe_allow_html=True)
    page = st.radio(
        "View", ["Quick View", "Custom Analysis"],
        label_visibility="collapsed",
        help="Quick View = FTD/WTD/MTD/YTD only. Custom Analysis = pick a "
             "specific month, year, or date range.")

if page == "Quick View":
    page_quick_view()
else:
    page_custom_view()
