from functools import lru_cache
import re
import unicodedata

import pandas as pd
import plotly.express as px
import requests

# ---------------------------------------------------------------------------
# Code from the notebook (unchanged)
# ---------------------------------------------------------------------------

BASE_URL = "https://data.seattle.gov/resource/tmmm-ytt6.json"
_SESSION = requests.Session()

TARGET_BOOKS = [
    "Charlie and the Chocolate Factory",
    "Charlotte's Web",
    "Dune",
    "Harry Potter and the Sorcerer's Stone",
    "Matilda",
    "Pride and Prejudice",
    "The Cat in the Hat",
    "The Giver",
    "The Great Gatsby",
    "The Hobbit",
    "The Hunger Games",
    "To Kill a Mockingbird",
    "The Very Hungry Caterpillar",
    "Twilight",
]

BLOCKED_SUBTITLE_WORDS = {
    "zombies",
    "mashup",
    "parody",
    "guide",
    "study",
    "summary",
    "companion",
    "workbook",
    "coloring",
    "box set",
    "boxed set",
    "collection",
    "omnibus",
    "trilogy",
    "series",
    "book 1",
    "book one",
    "vol.",
    "volume",
}

POPULAR_BOOK_WHERE_CLAUSES = [
    "LOWER(title) LIKE '%charlie and the chocolate%'",
    "LOWER(title) LIKE '%charlotte%web%'",
    "LOWER(title) LIKE '%dune%'",
    "LOWER(title) LIKE '%sorcerer%stone%'",
    "LOWER(title) LIKE '%matilda%'",
    "LOWER(title) LIKE '%pride and prejudice%'",
    "LOWER(title) LIKE '%cat in the hat%'",
    "LOWER(title) LIKE '%the giver%'",
    "LOWER(title) LIKE '%great gatsby%'",
    "LOWER(title) LIKE '%the hobbit%'",
    "LOWER(title) LIKE '%hunger games%'",
    "LOWER(title) LIKE '%kill a mockingbird%'",
    "LOWER(title) LIKE '%very hungry caterpillar%'",
    "LOWER(title) LIKE '%twilight%'",
]


def query_spl(params):
    """
    Execute a SoQL query against the Seattle Public Library dataset.
    """
    response = _SESSION.get(
        BASE_URL,
        params=params,
        timeout=120,
    )

    if response.status_code != 200:
        print("API Error:", response.status_code)
        print("Error details:", response.text)

    response.raise_for_status()

    return pd.DataFrame(response.json())


def get_medium_trends():
    """
    Retrieve monthly checkout totals by material type
    and physical/digital classification.
    """

    params = {
        "$select": (
            "checkoutyear, "
            "checkoutmonth, "
            "usageclass, "
            "materialtype, "
            "SUM(checkouts) AS total_checkouts"
        ),

        "$group": (
            "checkoutyear, "
            "checkoutmonth, "
            "usageclass, "
            "materialtype"
        ),

        "$order": (
            "checkoutyear ASC, "
            "checkoutmonth ASC"
        ),

        "$limit": 50000
    }

    df = query_spl(params)

    if df.empty:
        return df

    # Create a proper date column
    df["date"] = pd.to_datetime(
        dict(
            year=df["checkoutyear"].astype(int),
            month=df["checkoutmonth"].astype(int),
            day=1
        )
    )

    # Convert checkout totals to numeric
    df["total_checkouts"] = pd.to_numeric(
        df["total_checkouts"]
    )

    return df


def categorize_medium(material):
    material = str(material).upper()

    if any(x in material for x in [
        "VIDEODISC", "VIDEOCASS", "VIDEOREC",
        "VIDEOCART", "MOTIONPICT", "MOVIE",
        "VIDEO"
    ]):
        return "Video & Movies"

    elif any(x in material for x in [
        "AUDIOBOOK", "SOUNDDISC", "SOUNDCASS",
        "SOUNDREC"
    ]):
        return "Audiobooks & Audio"

    elif any(x in material for x in [
        "MUSIC", "SONG"
    ]):
        return "Music"

    elif "EBOOK" in material:
        return "Ebooks"

    elif any(x in material for x in [
        "BOOK", "PRINT", "MAGAZINE"
    ]):
        return "Books & Print"

    else:
        return "Other Materials"


def _clean_text(text: str) -> str:
    if not isinstance(text, str):
        return ""
    text = unicodedata.normalize("NFKC", text).lower()
    text = text.replace("’", "'").replace("‘", "'").replace("`", "'")
    return text


def _strip_edition_tags(title: str) -> str:
    title = re.split(r"\s+/\s+", title, maxsplit=1)[0]
    prev = None
    while prev != title:
        prev = title
        title = re.sub(r"\s*[\(\[][^\)\]]*[\)\]]\s*", " ", title)
    return title.strip()


def match_canonical_book(raw_title: str):
    if not isinstance(raw_title, str) or not raw_title.strip():
        return None

    cleaned = _clean_text(raw_title)
    without_editions = _strip_edition_tags(cleaned)

    parts = re.split(r"\s*:\s*", without_editions, maxsplit=1)
    main_part = re.sub(r"[^\w\s']", " ", parts[0])
    main_part = re.sub(r"\s+", " ", main_part).strip()
    subtitle_part = parts[1] if len(parts) > 1 else ""

    for canonical in TARGET_BOOKS:
        target_norm = re.sub(r"[^\w\s']", " ", _clean_text(canonical))
        target_norm = re.sub(r"\s+", " ", target_norm).strip()

        if main_part != target_norm:
            continue

        if subtitle_part:
            sub_norm = re.sub(r"\s+", " ", subtitle_part).strip()
            if any(word in sub_norm for word in BLOCKED_SUBTITLE_WORDS):
                continue
            allowed_subtitles = {
                "",
                "a novel",
                "novel",
                "a children's story",
                "children's story",
                "unabridged",
                "abridged",
            }
            if sub_norm not in allowed_subtitles:
                continue

        return canonical

    return None


def get_popular_book_trends(start_year: int = 2015, end_year: int | None = None) -> pd.DataFrame:
    """
    Retrieve monthly checkouts across editions for TARGET_BOOKS without truncating
    later months in multi-year queries.
    """
    if end_year is None:
        end_year = 2026

    title_filter = "(" + " OR ".join(POPULAR_BOOK_WHERE_CLAUSES) + ")"
    page_size = 50000
    frames = []

    for yr in range(start_year, end_year + 1):
        offset = 0
        while True:
            params = {
                "$select": "checkoutyear, checkoutmonth, title, SUM(checkouts) AS monthly_checkouts",
                "$where": f"checkoutyear={yr} AND {title_filter}",
                "$group": "checkoutyear, checkoutmonth, title",
                "$order": "checkoutmonth ASC, title ASC",
                "$limit": page_size,
                "$offset": offset,
            }
            page_df = query_spl(params)
            if page_df is None or page_df.empty:
                break

            frames.append(page_df)
            if len(page_df) < page_size:
                break
            offset += page_size

    if not frames:
        return pd.DataFrame(columns=["canonical_book", "date", "monthly_checkouts"])

    df = pd.concat(frames, ignore_index=True)
    df["monthly_checkouts"] = pd.to_numeric(df["monthly_checkouts"], errors="coerce").fillna(0)
    df["canonical_book"] = df["title"].map(match_canonical_book)

    filtered = df.dropna(subset=["canonical_book"]).copy()
    if filtered.empty:
        return pd.DataFrame(columns=["canonical_book", "date", "monthly_checkouts"])

    filtered["year"] = pd.to_numeric(filtered["checkoutyear"], errors="coerce").astype("Int64")
    filtered["month"] = pd.to_numeric(filtered["checkoutmonth"], errors="coerce").astype("Int64")
    filtered = filtered.dropna(subset=["year", "month"])

    filtered["date"] = pd.to_datetime(
        dict(
            year=filtered["year"].astype(int),
            month=filtered["month"].astype(int),
            day=1,
        )
    )

    monthly_df = (
        filtered.groupby(["canonical_book", "date"], as_index=False)["monthly_checkouts"]
        .sum()
        .sort_values(["canonical_book", "date"])
        .reset_index(drop=True)
    )
    monthly_df["monthly_checkouts"] = monthly_df["monthly_checkouts"].astype(int)
    return monthly_df


def build_popular_books_figure(monthly_df: pd.DataFrame):
    """
    Build an interactive Plotly line figure with a book selector dropdown.
    """
    books = [b for b in TARGET_BOOKS if b in set(monthly_df["canonical_book"])]
    if not books:
        return px.line(title="Monthly Checkouts for Selected Popular Books (No Matches)")

    default_book = books[0]
    initial_df = monthly_df[monthly_df["canonical_book"] == default_book]

    fig = px.line(
        initial_df,
        x="date",
        y="monthly_checkouts",
        markers=True,
        title=f"Monthly Checkouts Over Time: {default_book}",
        labels={"date": "Month", "monthly_checkouts": "Total Checkouts"},
    )

    buttons = []
    for book in books:
        sub = monthly_df[monthly_df["canonical_book"] == book]
        buttons.append(
            dict(
                label=book,
                method="update",
                args=[
                    {"x": [sub["date"]], "y": [sub["monthly_checkouts"]]},
                    {"title": f"Monthly Checkouts Over Time: {book}"},
                ],
            )
        )

    fig.update_layout(
        updatemenus=[
            dict(
                active=0,
                buttons=buttons,
                x=0.0,
                y=1.18,
                xanchor="left",
                yanchor="top",
            )
        ],
        margin=dict(t=110),
        hovermode="x unified",
    )
    return fig


# ---------------------------------------------------------------------------
# Dashboard glue: the notebook's plotting code, returning figures instead of
# calling fig.show(). Results are cached so the (slow) API call only happens
# the first time the page is opened.
# ---------------------------------------------------------------------------

@lru_cache(maxsize=1)
def get_figures():
    medium_data = get_medium_trends()

    medium_data["medium_category"] = (
        medium_data["materialtype"].apply(categorize_medium)
    )

    # plot total checkouts over time
    total_data = medium_data.groupby(
        "date",
        as_index=False
    )["total_checkouts"].sum()

    fig_total = px.line(
        total_data,
        x="date",
        y="total_checkouts",
        title="Total Seattle Public Library Checkouts Over Time",
        labels={
            "date": "Month",
            "total_checkouts": "Total Checkouts"
        }
    )

    # plot checkouts by material category
    category_data = medium_data.groupby(
        ["date", "medium_category"],
        as_index=False
    )["total_checkouts"].sum()

    fig_category = px.area(
        category_data,
        x="date",
        y="total_checkouts",
        color="medium_category",
        title="Library Checkouts by Material Category",
        labels={
            "date": "Month",
            "total_checkouts": "Total Checkouts",
            "medium_category": "Material Category"
        }
    )

    # compare physical vs digital
    usage_data = medium_data.groupby(
        ["date", "usageclass"],
        as_index=False
    )["total_checkouts"].sum()

    fig_usage = px.line(
        usage_data,
        x="date",
        y="total_checkouts",
        color="usageclass",
        title="Physical vs. Digital Library Checkouts",
        labels={
            "date": "Month",
            "total_checkouts": "Total Checkouts",
            "usageclass": "Usage Class"
        }
    )

    latest_year = int(medium_data["checkoutyear"].max()) if not medium_data.empty else 2026
    popular_book_data = get_popular_book_trends(start_year=2015, end_year=latest_year)
    fig_popular_books = build_popular_books_figure(popular_book_data)

    return fig_total, fig_category, fig_usage, fig_popular_books
