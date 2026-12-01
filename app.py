import base64
import io
from urllib.parse import quote

import pandas as pd
import plotly.graph_objects as go
from dash import Dash, Input, Output, State, dash_table, dcc, html

from database_insights import get_figures
from recommendations import KEY_COLUMNS, get_recommendations, prepare_goodreads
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
    return fig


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
                html.Nav(
                    className="nav",
                    children=[
                        dcc.Link(name, href=path, id=NAV_IDS[path], className="nav-link")
                        for path, name in PAGES.items()
                    ],
                ),
                dcc.Loading(html.Div(id="page-content"), type="default", color=GREEN),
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
    return data, f"{filename}: {len(df)} rows, {len(df.columns)} columns"


@app.callback(
    Output("page-content", "children"),
    Input("url", "pathname"),
    Input("data-store", "data"),
)
def render_page(pathname, stored):
    if pathname == "/database-insights":
        try:
            figures = get_figures()
        except Exception as e:
            return html.Div(
                [
                    html.H2(PAGES[pathname]),
                    html.Div(f"Could not load Seattle library data: {e}", className="error"),
                ]
            )
        return html.Div(
            [
                html.H2(PAGES[pathname]),
                *[dcc.Graph(figure=style_figure(fig)) for fig in figures],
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
        try:
            original = pd.read_json(io.StringIO(stored["df"]), orient="split")
            prepared_gr = prepare_goodreads(original)
            result = compare_goodreads_to_top_20(prepared_gr)
        except Exception as e:
            return html.Div(
                [html.H2(PAGES[pathname]), html.Div(f"Something went wrong: {e}", className="error")]
            )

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
            ],
        )

        matched_df = result["matched_books"]
        if matched_df.empty:
            matched_section = html.P("No matches found between your rated books and the top 20.")
        else:
            matched_section = dash_table.DataTable(
                data=matched_df.to_dict("records"),
                columns=[{"name": c, "id": c} for c in matched_df.columns],
                page_size=10,
                **TABLE_STYLE,
            )

        top_20_df = result["top_20_table"].astype({"in_user_goodreads": str})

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
                    columns=[{"name": c, "id": c} for c in top_20_df.columns],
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
        try:
            original = pd.read_json(io.StringIO(stored["df"]), orient="split")
            df, recs, profile = get_recommendations(original)
        except Exception as e:
            return html.Div(
                [html.H2(PAGES[pathname]), html.Div(f"Something went wrong: {e}", className="error")]
            )

        # Taste profile summary
        top_subjects = ", ".join(f"{s} ({c})" for s, c in profile["subjects"].most_common(10))
        formats = ", ".join(f"{f} ({c})" for f, c in profile["formats"].most_common())
        years = f"{min(profile['years'])}–{max(profile['years'])}" if profile["years"] else "n/a"
        profile_box = html.Div(
            className="profile",
            children=[
                html.P(f"Built from {profile['n_books']} of your rated books found in the Seattle library data."),
                html.P([html.B("Top subjects: "), top_subjects or "none found"]),
                html.P([html.B("Formats: "), formats or "none found"]),
                html.P([html.B("Publication years: "), years]),
            ],
        )

        if recs.empty:
            recs_section = html.P("No recommendations found.")
        else:
            recs_section = dash_table.DataTable(
                data=recs.to_dict("records"),
                columns=[{"name": c, "id": c} for c in recs.columns],
                **TABLE_STYLE,
            )

        shown = KEY_COLUMNS + ["Library Subjects", "Library Formats", "Library Pub Year", "In Library Data"]
        matched_df = df[shown].astype({"In Library Data": str})

        return html.Div(
            [
                html.H2(PAGES[pathname]),
                html.H3("Your taste profile"),
                profile_box,
                html.H3("Recommendations"),
                recs_section,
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
    app.run(debug=True)
