import base64
import hashlib
import io
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from urllib.parse import quote

import pandas as pd
import plotly.graph_objects as go
from dash import Dash, Input, Output, State, ctx, dash_table, dcc, html
from dash.exceptions import PreventUpdate

import database_insights as di
from database_insights import get_figures
from recommendations import (
    KEY_COLUMNS,
    SUBJECT_CATEGORIES,
    get_latest_month,
    match_library,
    prepare_goodreads,
    recommend_books,
)
from taste_comparison import compare_goodreads_to_top_20

# ---------------------------------------------------------------------------
# Theme: walnut brown, mustard yellow and library green on a pale sage page
# ---------------------------------------------------------------------------
WALNUT = "#3E2A1C"
BARK = "#6B4A2F"
GREEN = "#2E6B3F"
MUSTARD = "#E0A526"
SAGE = "#EDF0DD"
PAPER = "#FBFAF0"

BOOK_ICON_SVG = f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 48 48" fill="none">
<path d="M24 11c-4-3-10-4-18-3v29c8-1 14 0 18 3 4-3 10-4 18-3V8c-8-1-14 0-18 3z" fill="{MUSTARD}"/>
<path d="M24 11v29" stroke="{WALNUT}" stroke-width="2"/>
<path d="M10 15c4-.4 8 .2 11 1.6M10 21c4-.4 8 .2 11 1.6M27 16.6c3-1.4 7-2 11-1.6M27 22.6c3-1.4 7-2 11-1.6" stroke="{WALNUT}" stroke-width="1.6" stroke-linecap="round"/>
<path d="M4 38.5c8-1 14 0 20 3 6-3 12-4 20-3" stroke="{GREEN}" stroke-width="3" stroke-linecap="round"/>
</svg>"""
BOOK_ICON = "data:image/svg+xml;utf8," + quote(BOOK_ICON_SVG)

app = Dash(__name__, suppress_callback_exceptions=True)
app.title = "ShelfHelp"

app.index_string = (
    """<!DOCTYPE html>
<html lang="en">
<head>
    {%metas%}
    <title>{%title%}</title>
    <link rel="icon" href=\""""
    + BOOK_ICON
    + """\">
    <link rel="preconnect" href="https://fonts.googleapis.com">
    <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
    <link href="https://fonts.googleapis.com/css2?family=Fraunces:opsz,wght@9..144,600;9..144,700&family=Karla:wght@400;700&display=swap" rel="stylesheet">
    {%css%}
    <style>
        :root {
            --walnut: #3E2A1C;
            --bark: #6B4A2F;
            --green: #2E6B3F;
            --green-tint: #DCE7CB;
            --mustard: #E0A526;
            --sage: #EDF0DD;
            --paper: #FBFAF0;
            --line: #D9D2BC;
        }
        * { box-sizing: border-box; }
        body {
            margin: 0;
            background: var(--sage);
            color: var(--walnut);
            font-family: "Karla", system-ui, -apple-system, "Segoe UI", sans-serif;
            font-size: 16px;
            line-height: 1.55;
        }
        h1, h2, h3 {
            font-family: "Fraunces", Georgia, "Times New Roman", serif;
            line-height: 1.2;
        }
        h2 { font-size: 1.9rem; margin: 0 0 12px; color: var(--walnut); }
        h3 { font-size: 1.25rem; margin: 28px 0 8px; color: var(--green); }

        .site-header {
            background: var(--walnut);
            border-bottom: 4px solid var(--mustard);
            padding: 14px 24px;
        }
        .header-inner { display: flex; align-items: center; gap: 14px; max-width: 960px; margin: 0 auto; }
        .brand-icon { width: 44px; height: 44px; flex: none; }
        .brand-title { margin: 0; font-size: 2rem; color: #F7EFD8; letter-spacing: 0.01em; }

        .container { max-width: 960px; margin: 0 auto; padding: 28px 24px 60px; }

        .upload-box {
            width: 100%;
            padding: 26px 16px;
            text-align: center;
            border: 2px dashed var(--bark);
            border-radius: 8px;
            background: var(--paper);
            cursor: pointer;
        }
        .upload-box:hover, .upload-box-active { border-color: var(--green); background: var(--green-tint); }
        .upload-box a { color: var(--green); font-weight: 700; text-decoration: underline; }
        #file-info { margin: 12px 0 22px; color: var(--bark); }

        .nav { display: flex; flex-wrap: wrap; gap: 10px; margin-bottom: 28px; }
        .nav-link {
            padding: 10px 18px;
            border: 2px solid var(--green);
            border-radius: 999px;
            color: var(--green);
            font-weight: 700;
            text-decoration: none;
        }
        .nav-link:hover { background: var(--green-tint); }
        .nav-link.active { background: var(--mustard); border-color: var(--mustard); color: var(--walnut); }
        .nav-link:focus-visible, .text-link:focus-visible, .upload-box:focus-visible {
            outline: 3px solid var(--mustard);
            outline-offset: 2px;
        }

        .text-link { color: var(--green); font-weight: 700; }
        .error { color: #9B2C1F; font-weight: 700; }
        .profile p { margin: 4px 0; max-width: 75ch; }
        .filter-row { display: flex; align-items: center; flex-wrap: wrap; gap: 12px; margin: 4px 0 14px; }
        .filter-row label { font-weight: 700; }
        .note { margin: 0 0 10px; color: var(--bark); font-size: 0.95rem; }

        .job-status { margin: -10px 0 22px; font-size: 0.9rem; color: var(--bark); }
        .job-status .job-item { display: inline-block; margin-right: 18px; }
        .status {
            display: flex;
            align-items: flex-start;
            gap: 14px;
            padding: 16px 18px;
            background: var(--paper);
            border-left: 5px solid var(--mustard);
            border-radius: 4px;
        }
        .spinner {
            flex: none;
            width: 22px;
            height: 22px;
            margin-top: 2px;
            border: 3px solid var(--green-tint);
            border-top-color: var(--green);
            border-radius: 50%;
            animation: spin 0.9s linear infinite;
        }
        @keyframes spin { to { transform: rotate(360deg); } }
        @media (prefers-reduced-motion: reduce) { .spinner { animation: none; } }
    </style>
</head>
<body>
    {%app_entry%}
    <footer>
        {%config%}
        {%scripts%}
        {%renderer%}
    </footer>
</body>
</html>"""
)

TABLE_STYLE = {
    "style_table": {"overflowX": "auto", "border": f"1px solid #D9D2BC"},
    "style_cell": {
        "textAlign": "left",
        "maxWidth": "300px",
        "overflow": "hidden",
        "textOverflow": "ellipsis",
        "padding": "8px 10px",
        "fontFamily": "Karla, system-ui, sans-serif",
        "fontSize": "14px",
        "color": WALNUT,
        "backgroundColor": PAPER,
        "border": "none",
        "borderBottom": "1px solid #E4DEC8",
    },
    "style_header": {
        "backgroundColor": WALNUT,
        "color": "#F7EFD8",
        "fontWeight": "700",
        "borderBottom": f"3px solid {MUSTARD}",
    },
    "style_data_conditional": [
        {"if": {"row_index": "odd"}, "backgroundColor": "#F1F2DF"},
    ],
}

COLORWAY = [GREEN, MUSTARD, BARK, "#8FB573", "#B8791F", "#A9C28F"]


def style_figure(fig):
    """Apply the ShelfHelp colors and fonts to a plotly figure (without changing the original)."""
    fig = go.Figure(fig)
    fig.update_layout(
        colorway=COLORWAY,
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font=dict(family="Karla, system-ui, sans-serif", color=WALNUT),
        title_font=dict(family="Fraunces, Georgia, serif", size=20, color=WALNUT),
    )
    fig.update_xaxes(gridcolor="rgba(62,42,28,0.12)", linecolor=BARK)
    fig.update_yaxes(gridcolor="rgba(62,42,28,0.12)", linecolor=BARK)
    # plotly express sets trace colors explicitly, so recolor each trace too
    for i, trace in enumerate(fig.data):
        color = COLORWAY[i % len(COLORWAY)]
        trace.update(line=dict(color=color))
        if getattr(trace, "fillcolor", None) is not None or trace.fill:
            trace.update(fillcolor=color)
        if "markers" in (getattr(trace, "mode", None) or ""):
            trace.update(marker=dict(color=color))
    return fig


# ---------------------------------------------------------------------------
# Background loading (so pages are ready without clicking between tabs)
#   - Database Insights starts loading when the app starts (it doesn't need your upload).
#   - Taste Comparison and Recommendations start the moment you upload a file.
#   - Each page shows progress and fills in by itself when ready.
# ---------------------------------------------------------------------------
MAX_PROFILE_BOOKS = 20          # how many of your highest-rated books are looked up
POPULAR_START_YEAR = 2023       # first year of the "popular books" chart
CACHE_TTL_SECONDS = 24 * 60 * 60
JOB_ATTEMPTS = 3                # a failed job is retried (finished lookups are cached)
POLL_MS = 2000                  # how often the page checks on the background jobs
INSIGHTS_CACHE_DIR = Path(__file__).parent / ".insights-cache"

API_POOL = ThreadPoolExecutor(max_workers=8, thread_name_prefix="shelfhelp-api")

# A free Socrata app token (set SOCRATA_APP_TOKEN) avoids the throttling anonymous
# requests get when several queries run at once.
if os.environ.get("SOCRATA_APP_TOKEN") and hasattr(di, "_SESSION"):
    di._SESSION.headers["X-App-Token"] = os.environ["SOCRATA_APP_TOKEN"]


def disk_cached(name, fn):
    """Call fn(), saving the DataFrame it returns to disk for a day."""
    path = INSIGHTS_CACHE_DIR / f"{name}.pkl"
    if path.exists() and time.time() - path.stat().st_mtime < CACHE_TTL_SECONDS:
        try:
            return pd.read_pickle(path)
        except Exception:
            pass  # unreadable cache file: just recompute
    start = time.time()
    result = fn()
    print(f"[ShelfHelp] {name}: {time.time() - start:.1f}s")
    try:
        INSIGHTS_CACHE_DIR.mkdir(exist_ok=True)
        result.to_pickle(path)
    except Exception:
        pass  # caching is best-effort
    return result


# --- Database Insights: the two big queries, saved to disk and run in parallel ---
_original_medium_trends = di.get_medium_trends
_original_popular_trends = di.get_popular_book_trends
_popular_futures = {}
_popular_lock = threading.Lock()


def _popular_year(year):
    """Start (or reuse) the popular-books query for one year, running in the background."""
    with _popular_lock:
        future = _popular_futures.get(year)
        if future is None or (future.done() and future.exception() is not None):
            future = API_POOL.submit(
                disk_cached,
                f"popular_books_{year}",
                lambda: _original_popular_trends(start_year=year, end_year=year),
            )
            _popular_futures[year] = future
        return future


def fast_medium_trends():
    return disk_cached("medium_trends", _original_medium_trends)


def fast_popular_trends(start_year=POPULAR_START_YEAR, end_year=None):
    """Same result as get_popular_book_trends, but each year is queried in parallel."""
    if end_year is None:
        end_year = 2026
    frames = [_popular_year(y).result() for y in range(start_year, end_year + 1)]
    frames = [f for f in frames if not f.empty]
    if not frames:
        return pd.DataFrame(columns=["canonical_book", "date", "monthly_checkouts"])
    return (
        pd.concat(frames, ignore_index=True)
        .sort_values(["canonical_book", "date"])
        .reset_index(drop=True)
    )


# get_figures() looks these up by name when it runs, so it picks up the faster versions
di.get_medium_trends = fast_medium_trends
di.get_popular_book_trends = fast_popular_trends


def compute_insights(set_stage):
    set_stage("Loading checkout history and popular-book trends")
    for year in range(POPULAR_START_YEAR, date.today().year + 1):
        _popular_year(year)  # start these now, alongside the main checkout query
    return [style_figure(fig) for fig in get_figures()]


# --- Book Recommendations: look up your top-rated books, then search for matches ---
def compute_recommendations(df_json, set_stage):
    original = pd.read_json(io.StringIO(df_json), orient="split")
    prepared = prepare_goodreads(original)
    top_rated = (
        prepared.sort_values("My Rating", ascending=False, kind="stable")
        .head(MAX_PROFILE_BOOKS)
        .reset_index(drop=True)
    )

    latest = API_POOL.submit(get_latest_month)  # runs while the ISBN lookups run
    set_stage(f"Matching your {len(top_rated)} highest-rated books to the Seattle library")
    matched = match_library(top_rated)

    set_stage("Finding books you might like")
    recs, profile = recommend_books(matched, original, latest_year=latest.result()[0])
    return matched, recs, profile


# --- Book Taste Comparison: same comparison as before, now started on upload and timed ---
def compute_taste_comparison(df_json, set_stage):
    set_stage("Comparing your books to this month's top 20")
    original = pd.read_json(io.StringIO(df_json), orient="split")
    return compare_goodreads_to_top_20(original)


# --- Tiny background-job manager ---
class Job:
    def __init__(self, stage):
        self.status = "running"   # running, done or error
        self.stage = stage
        self.result = None
        self.error = None
        self.started = time.time()
        self.finished = None
        self.shown = False        # True once the finished page has been drawn in the browser

    def set_stage(self, text):
        self.stage = text

    @property
    def elapsed(self):
        return int((self.finished or time.time()) - self.started)


JOBS = {}
_jobs_lock = threading.Lock()


def _run_job(name, job, fn):
    for attempt in range(1, JOB_ATTEMPTS + 1):
        try:
            job.result = fn(job.set_stage)
            job.status = "done"
            break
        except Exception as e:
            job.error = f"{type(e).__name__}: {e}"
            print(f"[ShelfHelp] {name} failed (attempt {attempt}/{JOB_ATTEMPTS}): {job.error}")
            if attempt < JOB_ATTEMPTS:
                job.set_stage(f"Retrying after an error (attempt {attempt + 1} of {JOB_ATTEMPTS})")
                time.sleep(3 * attempt)
            else:
                job.status = "error"
    job.finished = time.time()
    print(f"[ShelfHelp] {name}: {job.status} after {job.elapsed}s")


def ensure_job(name, fn, stage, retry_failed=False):
    """Start the job if it hasn't been started yet (safe to call as often as you like)."""
    with _jobs_lock:
        job = JOBS.get(name)
        if job is not None and not (job.status == "error" and retry_failed):
            return job
        job = Job(stage)
        JOBS[name] = job
    threading.Thread(target=_run_job, args=(name, job, fn), daemon=True).start()
    return job


def ensure_insights_job(retry_failed=False):
    return ensure_job("insights", compute_insights, "Loading Seattle checkout data", retry_failed)


def upload_hash(stored):
    return hashlib.md5(stored["df"].encode()).hexdigest()


def recs_job_name(stored):
    return "recs:" + upload_hash(stored)


def ensure_recs_job(stored, retry_failed=False):
    if not stored:
        return None
    df_json = stored["df"]
    return ensure_job(
        recs_job_name(stored),
        lambda set_stage: compute_recommendations(df_json, set_stage),
        "Matching your books to the Seattle library",
        retry_failed,
    )


def ensure_taste_job(stored, retry_failed=False):
    if not stored:
        return None
    df_json = stored["df"]
    return ensure_job(
        "taste:" + upload_hash(stored),
        lambda set_stage: compute_taste_comparison(df_json, set_stage),
        "Comparing your books to this month's top 20",
        retry_failed,
    )


def format_seconds(job):
    return "under a second" if job.elapsed < 1 else f"{job.elapsed} seconds"


def prewarm():
    """Start loading everything that doesn't depend on an upload."""
    ensure_insights_job()
    API_POOL.submit(lambda: get_latest_month())  # saved to disk, so the recommendations start faster


def loading_box(job, what):
    return html.Div(
        className="status",
        children=[
            html.Span(className="spinner"),
            html.Div(
                [
                    html.B(f"{what} is loading. "),
                    f"{job.stage} ({job.elapsed}s)",
                    html.Br(),
                    "This page fills in by itself when it's ready, so you can keep using the other tabs.",
                ]
            ),
        ],
    )


def already_shown(trigger, job):
    """A poll tick should not redraw a finished page (it would reset dropdowns and graphs)."""
    return trigger == "poll" and job.status != "running" and job.shown


def _trigger():
    """Which input fired the current callback (None for the first page load)."""
    try:
        return ctx.triggered_id
    except Exception:
        return None


PAGES = {
    "/database-insights": "Database Insights",
    "/book-taste-comparison": "Book Taste Comparison",
    "/book-recommendations": "Book Recommendations",
}
NAV_IDS = {path: "nav-" + path.strip("/") for path in PAGES}

app.layout = html.Div(
    children=[
        dcc.Location(id="url"),
        dcc.Store(id="data-store", storage_type="session"),
        dcc.Interval(id="poll", interval=POLL_MS),
        html.Header(
            className="site-header",
            children=html.Div(
                className="header-inner",
                children=[
                    html.Img(src=BOOK_ICON, className="brand-icon", alt=""),
                    html.H1("ShelfHelp", className="brand-title"),
                ],
            ),
        ),
        html.Main(
            className="container",
            children=[
                dcc.Upload(
                    id="upload-data",
                    children=html.Div(["Drag and drop a CSV file here, or ", html.A("select one")]),
                    className="upload-box",
                    className_active="upload-box upload-box-active",
                    multiple=False,
                ),
                html.Div(id="file-info"),
                html.Div(id="job-status", className="job-status"),
                html.Nav(
                    className="nav",
                    children=[
                        dcc.Link(name, href=path, id=NAV_IDS[path], className="nav-link")
                        for path, name in PAGES.items()
                    ],
                ),
                dcc.Loading(html.Div(id="page-content"), type="default", color=GREEN, delay_show=600),
            ],
        ),
    ],
)


@app.callback(
    [Output(NAV_IDS[path], "className") for path in PAGES],
    Input("url", "pathname"),
)
def highlight_nav(pathname):
    return ["nav-link active" if path == pathname else "nav-link" for path in PAGES]


@app.callback(
    Output("data-store", "data"),
    Output("file-info", "children"),
    Input("upload-data", "contents"),
    State("upload-data", "filename"),
    State("data-store", "data"),
)
def handle_upload(contents, filename, stored):
    if contents is None:
        if stored:
            ensure_recs_job(stored)
            ensure_taste_job(stored)
            return stored, f"{stored['filename']}: {stored['rows']} rows, {stored['cols']} columns"
        return None, "No file uploaded yet."

    try:
        _, content_string = contents.split(",")
        decoded = base64.b64decode(content_string)
        df = pd.read_csv(io.StringIO(decoded.decode("utf-8")))
    except Exception as e:
        return None, html.Div(f"Could not read file: {e}", className="error")

    data = {
        "filename": filename,
        "rows": len(df),
        "cols": len(df.columns),
        "df": df.to_json(orient="split"),
    }
    ensure_recs_job(data)  # start these right away, in the background
    ensure_taste_job(data)
    return data, f"{filename}: {len(df)} rows, {len(df.columns)} columns"


@app.callback(
    Output("job-status", "children"),
    Output("poll", "disabled"),
    Input("poll", "n_intervals"),
    Input("data-store", "data"),
    Input("url", "pathname"),
)
def update_status(_n, stored, _pathname):
    """Progress line under the upload box, and stop polling once everything has finished."""
    jobs = [("Database Insights", ensure_insights_job())]
    if stored:
        jobs.append(("Book Taste Comparison", ensure_taste_job(stored)))
        jobs.append(("Book Recommendations", ensure_recs_job(stored)))

    items = []
    for name, job in jobs:
        if job.status == "done":
            text = f"ready ({job.elapsed}s)"
        elif job.status == "error":
            text = "could not load"
        else:
            text = f"{job.stage}… ({job.elapsed}s)"
        if items:
            items.append(" · ")
        items.append(html.Span([html.B(f"{name}: "), text], className="job-item"))

    still_running = any(job.status == "running" for _, job in jobs)
    return items, not still_running


SUBJECT_OPTIONS = [{"label": "Any subject (a variety)", "value": "any"}] + [
    {"label": name, "value": name} for name in SUBJECT_CATEGORIES
]
CATEGORY_RESULTS = {}  # (upload, subject) -> recommendations, so picking a subject twice is instant


def recs_table(recs, category):
    if recs.empty:
        what = f"{category} " if category and category != "any" else ""
        return html.P(f"No {what}recommendations found. Try another subject.")
    table = dash_table.DataTable(
        data=recs.to_dict("records"),
        columns=[{"name": c, "id": c} for c in recs.columns],
        **TABLE_STYLE,
    )
    if category and category != "any":
        note = f"{category} books, ranked by how well they fit your taste."
        return html.Div([html.P(note, className="note"), table])
    return table


@app.callback(
    Output("recs-table", "children"),
    Input("subject-filter", "value"),
    State("data-store", "data"),
)
def show_recommendations(category, stored):
    """Fill the recommendations table: the variety already computed, or a search for one subject."""
    job = JOBS.get(recs_job_name(stored)) if stored else None
    if job is None or job.status != "done":
        raise PreventUpdate
    matched, recs, _profile = job.result

    if category and category != "any":
        key = (upload_hash(stored), category)
        if key not in CATEGORY_RESULTS:
            try:
                original = pd.read_json(io.StringIO(stored["df"]), orient="split")
                CATEGORY_RESULTS[key] = recommend_books(matched, original, category=category)[0]
            except Exception as e:
                return html.Div(f"Could not get {category} recommendations: {e}", className="error")
        recs = CATEGORY_RESULTS[key]
    return recs_table(recs, category)


POLLED_PAGES = ("/database-insights", "/book-taste-comparison", "/book-recommendations")


@app.callback(
    Output("page-content", "children"),
    Input("url", "pathname"),
    Input("data-store", "data"),
    Input("poll", "n_intervals"),
)
def render_page(pathname, stored, _n_intervals):
    trigger = _trigger()
    # The poll timer only matters for pages that wait on a background job. Any other page
    # (like Book Taste Comparison) is left alone instead of being rebuilt every few seconds.
    if trigger == "poll" and pathname not in POLLED_PAGES:
        raise PreventUpdate

    if pathname == "/database-insights":
        job = ensure_insights_job(retry_failed=trigger != "poll")
        if already_shown(trigger, job):
            raise PreventUpdate
        if job.status != "running":
            job.shown = True
        if job.status == "error":
            return html.Div(
                [
                    html.H2(PAGES[pathname]),
                    html.Div(
                        f"Could not load Seattle library data: {job.error}. "
                        "Switch tabs or refresh the page to try again.",
                        className="error",
                    ),
                ]
            )
        if job.status == "running":
            return html.Div([html.H2(PAGES[pathname]), loading_box(job, "Database Insights")])
        return html.Div(
            [
                html.H2(PAGES[pathname]),
                *[dcc.Graph(figure=fig) for fig in job.result],
            ]
        )

    if pathname == "/book-taste-comparison":
        if not stored:
            return html.Div(
                [
                    html.H2(PAGES[pathname]),
                    html.P("Upload your Goodreads CSV above to compare against the top 20 books."),
                ]
            )
        job = ensure_taste_job(stored, retry_failed=trigger != "poll")
        if already_shown(trigger, job):
            raise PreventUpdate
        if job.status != "running":
            job.shown = True
        if job.status == "error":
            return html.Div(
                [
                    html.H2(PAGES[pathname]),
                    html.Div(
                        f"Something went wrong: {job.error}. Switch tabs or refresh the page to try again.",
                        className="error",
                    ),
                ]
            )
        if job.status == "running":
            return html.Div([html.H2(PAGES[pathname]), loading_box(job, "Book Taste Comparison")])
        result = job.result

        period_label = (
            f"{result['month']}/{result['year']}"
            if result["year"] and result["month"]
            else "latest available month"
        )

        summary_box = html.Div(
            className="profile",
            children=[
                html.P(
                    f"Matched {result['overlap_count']} of {result['top_20_total']} top Seattle library books "
                    f"({period_label})."
                ),
                html.P(f"Ready in {format_seconds(job)} (counted from when you uploaded your file)."),
            ],
        )
        matched_df = result["matched_books"]

        if matched_df.empty:
            matched_section = html.P(
                "No matches found between your rated books and the top 20."
            )
        else:
            matched_display = (
                matched_df[
                    ["title", "creator", "total_checkouts", "My Rating"]
                ]
                .rename(
                    columns={
                        "title": "Title",
                        "creator": "Author",
                        "total_checkouts": "Checkouts this Month",
                        "My Rating": "Your Rating",
                    }
                )
            )

            matched_section = dash_table.DataTable(
                data=matched_display.to_dict("records"),
                columns=[
                    {"name": c, "id": c}
                    for c in matched_display.columns
                ],
                page_size=10,
                **TABLE_STYLE,
            )

        top_20_df = (
            result["top_20_table"][
                ["title", "creator", "total_checkouts", "rank"]
            ]
            .rename(
                columns={
                    "title": "Title",
                    "creator": "Author",
                    "total_checkouts": "Checkouts this Month",
                    "rank": "Popularity Rank",
                }
            )
        )

        return html.Div(
            [
                html.H2(PAGES[pathname]),
                html.H3("Match summary"),
                summary_box,
                html.H3("Matched books"),
                matched_section,
                html.H3("Top 20 Seattle library books"),
                dash_table.DataTable(
                    data=top_20_df.to_dict("records"),
                    columns=[
                        {"name": c, "id": c}
                        for c in top_20_df.columns
                    ],
                    page_size=20,
                    **TABLE_STYLE,
                ),
            ]
        )

    if pathname == "/book-recommendations":
        if not stored:
            return html.Div(
                [
                    html.H2(PAGES[pathname]),
                    html.P("Upload your Goodreads CSV above to get recommendations."),
                ]
            )
        job = ensure_recs_job(stored, retry_failed=trigger != "poll")
        if already_shown(trigger, job):
            raise PreventUpdate
        if job.status != "running":
            job.shown = True
        if job.status == "error":
            return html.Div(
                [
                    html.H2(PAGES[pathname]),
                    html.Div(
                        f"Something went wrong: {job.error}. Switch tabs or refresh the page to try again.",
                        className="error",
                    ),
                ]
            )
        if job.status == "running":
            return html.Div([html.H2(PAGES[pathname]), loading_box(job, "Book Recommendations")])

        df, _recs, profile = job.result

        # Taste profile summary
        top_subjects = ", ".join(f"{s} ({c})" for s, c in profile["subjects"].most_common(10))
        formats = ", ".join(f"{f} ({c})" for f, c in profile["formats"].most_common())
        years = f"{min(profile['years'])}–{max(profile['years'])}" if profile["years"] else "n/a"
        profile_box = html.Div(
            className="profile",
            children=[
                html.P(
                    f"Built from {profile['n_books']} of your {len(df)} highest-rated books "
                    "found in the Seattle library data."
                ),
                html.P([html.B("Top subjects: "), top_subjects or "none found"]),
                html.P([html.B("Formats: "), formats or "none found"]),
                html.P([html.B("Publication years: "), years]),
            ],
        )

        shown = KEY_COLUMNS + ["Library Subjects", "Library Formats", "Library Pub Year", "In Library Data"]
        matched_df = df[shown].astype({"In Library Data": str})

        return html.Div(
            [
                html.H2(PAGES[pathname]),
                html.H3("Your taste profile"),
                profile_box,
                html.H3("Recommendations"),
                html.Div(
                    className="filter-row",
                    children=[
                        html.Label("Subject", htmlFor="subject-filter"),
                        dcc.Dropdown(
                            id="subject-filter",
                            options=SUBJECT_OPTIONS,
                            value="any",
                            clearable=False,
                            style={"minWidth": "280px"},
                        ),
                    ],
                ),
                dcc.Loading(html.Div(id="recs-table"), type="default", color=GREEN, delay_show=600),
                html.H3("Your books matched to the library"),
                dash_table.DataTable(
                    data=matched_df.to_dict("records"),
                    columns=[{"name": c, "id": c} for c in matched_df.columns],
                    page_size=10,
                    **TABLE_STYLE,
                ),
            ]
        )

    if pathname in PAGES:
        # Blank dashboard for now. The uploaded data is available in `stored`.
        return html.Div(
            [
                html.H2(PAGES[pathname]),
                html.P("Nothing here yet."),
                dcc.Link("← Back to data preview", href="/", className="text-link"),
            ]
        )

    # Home: show a preview of the uploaded CSV
    if not stored:
        return None
    df = pd.read_json(io.StringIO(stored["df"]), orient="split")
    return dash_table.DataTable(
        data=df.to_dict("records"),
        columns=[{"name": c, "id": c} for c in df.columns],
        page_size=10,
        **TABLE_STYLE,
    )


if __name__ == "__main__":
    DEBUG = True
    # In debug mode Dash starts the app twice (a watcher and the real server); only start
    # the background loading in the real one.
    if not DEBUG or os.environ.get("WERKZEUG_RUN_MAIN") == "true":
        prewarm()
    app.run(debug=DEBUG)
