import pandas as pd
import re
import unicodedata
from database_insights import query_spl
from recommendations import clean_isbn

#defines list of materials considered books (does not include movies, songs, headphones, laptops, etc)
book_materials = ('BOOK','Audiobook','AUDIOBOOK','BOOK, ER','EBOOK','Ebook','ER, REGPRINT',
                   'LARGEPRINT','ER, PRINT', 'COMIC', 'REGPRINT', 'REGPRINT, SOUNDDISC','REGPRINT, VIEDOREC', 'PICTURE, VIDEODISC')

def get_latest_month():
    """
    Find the latest checkout year and month.
    """

    params = {
        "$select": "checkoutyear, checkoutmonth",
        "$order": "checkoutyear DESC, checkoutmonth DESC",
        "$limit": 1
    }

    df = query_spl(params)

    if df.empty:
        raise ValueError("No checkout data returned.")

    year = int(df.iloc[0]["checkoutyear"])
    month = int(df.iloc[0]["checkoutmonth"])

    return year, month

def normalize_title(title: str) -> str:
    '''
    Removes extra words and punctuation in titles so they can be compared between datasets
    '''
    if not isinstance(title, str):
        return ""
    text = unicodedata.normalize("NFKC", title).lower()
    # Strip trailing MARC statement of responsibility (" / Author Name.")
    text = re.split(r"\s+/\s+", text, maxsplit=1)[0]
    # Strip series tags like "(Dungeon Crawler Carl, #1)" or "(Book #2)"
    text = re.sub(r"\s*\([^)]*#\d+[^)]*\)", "", text)
    # Remove edition / format tags like (unabridged), (abridged), (large print), [sound recording]
    text = re.sub(
        r"\s*[\(\[]\s*(unabridged|abridged|large print|text|sound recording|electronic resource)[^\)\]]*[\)\]]",
        "",
        text,
    )
    # Strip common subtitle suffixes like ": a novel", ": a memoir", or trailing colons/slashes
    text = re.sub(r":\s*(a novel|a memoir|novel|memoir)\b.*$", "", text)
    text = re.sub(r"[:/]+$", "", text)
    # Collapse punctuation/whitespace differences
    text = re.sub(r"[^\w\s']", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def normalize_creator(creator: str) -> str:
    '''
    Removes unnecessary information from author name and converts to first middle last format
    '''
    if not isinstance(creator, str):
        return ""
    text = unicodedata.normalize("NFKC", creator).lower().strip()
    # Remove trailing birth/death years like ", 1972-" or ", 1950-2020"
    text = re.sub(r",?\s*\d{4}\s*-\s*\d{0,4}\.?$", "", text).strip()
    # Convert "Last, First Middle" -> "first middle last"
    if "," in text:
        parts = [p.strip() for p in text.split(",", 1)]
        if len(parts) == 2 and parts[1]:
            text = f"{parts[1]} {parts[0]}"
    text = re.sub(r"[^\w\s']", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def get_top_20_books():
    """
    Retrieves the top 20 most checked-out books for the latest available month, combining editions/formats.
    """
    year, month = get_latest_month()

    # Fetch more than 20 rows so split editions below rank 40 still roll up accurately
    params = {
        "$select": "title, creator, SUM(checkouts) AS total_checkouts",
        "$where": f"checkoutyear={year} AND checkoutmonth={month} AND materialtype IN {book_materials}",
        "$group": "title, creator",
        "$order": "total_checkouts DESC",
        "$limit": 300,
    }

    df = query_spl(params)

    if df.empty:
        raise ValueError("No checkout data found for the latest month.")

    df["total_checkouts"] = pd.to_numeric(df["total_checkouts"], errors="coerce").fillna(0)

    df["_title_key"] = df["title"].map(normalize_title)
    df["_creator_key"] = df["creator"].map(normalize_creator)

    # Keep the cleanest display title and creator for each combined group
    combined = (
        df.sort_values("total_checkouts", ascending=False)
        .groupby(["_title_key", "_creator_key"], as_index=False)
        .agg(
            title=("title", "first"),
            creator=("creator", "first"),
            total_checkouts=("total_checkouts", "sum"),
            editions_merged=("title", "count"),
        )
        .sort_values("total_checkouts", ascending=False)
        .head(20)
        .drop(columns=["_title_key", "_creator_key"])
        .reset_index(drop=True)
    )

    combined["total_checkouts"] = combined["total_checkouts"].astype(int)
    return combined, year, month

def compare_goodreads_to_top_20(
    goodreads_df: pd.DataFrame,
    top_20_df: pd.DataFrame | None = None,
    min_rating: float = 0,
) -> dict:
    """
    Compares a user's Goodreads library against the Top 20 Seattle library books
    for the latest month using normalized (title, creator) keys.
    """
    if top_20_df is None:
        top_20_df, year, month = get_top_20_books()
    else:
        year = int(top_20_df["checkoutyear"].iloc[0]) if "checkoutyear" in top_20_df.columns else None
        month = int(top_20_df["checkoutmonth"].iloc[0]) if "checkoutmonth" in top_20_df.columns else None

    # Clean Goodreads export, but allow custom rating threshold if desired
    cleaned_gr = goodreads_df.copy()
    cleaned_gr["My Rating"] = pd.to_numeric(cleaned_gr["My Rating"], errors="coerce")
    cleaned_gr = cleaned_gr[cleaned_gr["My Rating"] >= min_rating].copy()
    if "ISBN13" in cleaned_gr.columns:
        cleaned_gr["ISBN13"] = clean_isbn(cleaned_gr["ISBN13"])

    # Normalize keys on both datasets
    gr = cleaned_gr.copy()
    gr["_title_key"] = gr["Title"].map(normalize_title)
    gr["_creator_key"] = gr["Author"].map(normalize_creator)

    t20 = top_20_df.copy().reset_index(drop=True)
    t20["rank"] = t20.index + 1
    t20["_title_key"] = t20["title"].map(normalize_title)
    t20["_creator_key"] = t20["creator"].map(normalize_creator)

    # Match on (title_key, creator_key) first
    matched_pairs = pd.merge(
        gr,
        t20[["rank", "title", "creator", "total_checkouts", "_title_key", "_creator_key"]],
        on=["_title_key", "_creator_key"],
        how="inner",
        suffixes=("_goodreads", "_library"),
    )

    # Optional fallback: match on title_key alone when author string is blank/different
    unmatched_pair_gr = gr[
        ~gr.set_index(["_title_key", "_creator_key"]).index.isin(
            t20.set_index(["_title_key", "_creator_key"]).index
        )
    ]
    title_only_t20 = t20[t20["_creator_key"] == ""]
    matched_title_only = pd.merge(
        unmatched_pair_gr,
        title_only_t20[["rank", "title", "creator", "total_checkouts", "_title_key"]],
        on="_title_key",
        how="inner",
        suffixes=("_goodreads", "_library"),
    )

    matched_books = pd.concat([matched_pairs, matched_title_only], ignore_index=True)

    # Annotate Goodreads rows with whether they appear in the Top 20
    matched_title_keys = set(matched_books["_title_key"])
    gr_annotated = cleaned_gr.assign(
        in_top_20=gr["_title_key"].isin(matched_title_keys)
    )

    # Annotate Top 20 table with whether the user has read/rated it
    user_title_keys = set(gr["_title_key"])
    top_20_annotated = t20.assign(
        in_user_goodreads=t20["_title_key"].isin(user_title_keys)
    ).drop(columns=["_title_key", "_creator_key"])

    overlap_count = top_20_annotated["in_user_goodreads"].sum()

    return {
        "year": year,
        "month": month,
        "overlap_count": int(overlap_count),
        "top_20_total": len(top_20_annotated),
        "matched_books": matched_books.drop(columns=["_title_key", "_creator_key"], errors="ignore"),
        "top_20_table": top_20_annotated,
        "goodreads_annotated": gr_annotated,
    }