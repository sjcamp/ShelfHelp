from functools import lru_cache

import pandas as pd
import plotly.express as px
import requests

# ---------------------------------------------------------------------------
# Code from the notebook (unchanged)
# ---------------------------------------------------------------------------

BASE_URL = "https://data.seattle.gov/resource/tmmm-ytt6.json"


def query_spl(params):
    """
    Execute a SoQL query against the Seattle Public Library dataset.
    """

    response = requests.get(
        BASE_URL,
        params=params,
        timeout=120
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

    return fig_total, fig_category, fig_usage
