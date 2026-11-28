"""
Book recommendations workflow (built step by step).

Step 1: take the uploaded Goodreads CSV and drop the columns we don't need.
Step 2: drop unrated / low-rated books and clean ISBN13 so it matches the
        Seattle library data.
Step 3: match each remaining book to the Seattle library data by ISBN and attach
        the library's subjects, formats and publication year.
Step 4: use the matched books to recommend other books from the Seattle library
        based on subject overlap, medium overlap and publication year.
"""
import hashlib
import json
import re
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd

from database_insights import query_spl

# Step 1: columns to drop from the Goodreads export
COLUMNS_TO_DROP = ["Book Id", "Date Read", "Read Count", "Owned Copies"]

# Step 2: books rated below this (including unrated, which Goodreads stores as 0) are dropped
MIN_RATING = 2.5

# Columns we'll lean on most for the recommendations (used in later steps)
KEY_COLUMNS = [
    "Title",
    "Author",
    "ISBN13",
    "My Rating",
    "Original Publication Year",
    "Binding",
]


def prepare_goodreads(df):
    """Drop the unneeded columns from a Goodreads export and return a new DataFrame."""
    missing = [c for c in KEY_COLUMNS if c not in df.columns]
    if missing:
        raise ValueError(
            f"This doesn't look like a Goodreads export. Missing columns: {', '.join(missing)}"
        )

    df = df.drop(columns=COLUMNS_TO_DROP, errors="ignore")

    # Step 2a: drop unrated (0) and low-rated books
    df = df[pd.to_numeric(df["My Rating"], errors="coerce") >= MIN_RATING]

    # Step 2b: clean ISBN13 (Goodreads exports it as ="9781594744426")
    df = df.assign(ISBN13=clean_isbn(df["ISBN13"]))

    return df.reset_index(drop=True)


def clean_isbn(series):
    """Strip Goodreads' ="..." wrapper so only the digits remain (matches the Seattle ISBN format)."""
    return series.astype(str).str.replace(r'[^0-9Xx]', '', regex=True)


# ---------------------------------------------------------------------------
# Step 3: match the user's books to the Seattle library data by ISBN
# ---------------------------------------------------------------------------

# Speed: API responses are saved to disk for a day, so repeat visits (even after
# restarting the app) don't hit the slow Seattle API again.
CACHE_DIR = Path(__file__).parent / ".cache"
CACHE_TTL_SECONDS = 24 * 60 * 60


def cached_query(params):
    """query_spl with a one-day on-disk cache keyed by the query parameters."""
    key = hashlib.md5(json.dumps(params, sort_keys=True).encode()).hexdigest()
    path = CACHE_DIR / f"{key}.pkl"
    if path.exists() and time.time() - path.stat().st_mtime < CACHE_TTL_SECONDS:
        try:
            return pd.read_pickle(path)
        except Exception:
            pass  # corrupt cache file: just query again

    df = query_spl(params)
    try:
        CACHE_DIR.mkdir(exist_ok=True)
        df.to_pickle(path)
    except Exception:
        pass  # caching is best-effort
    return df


def isbn_tokens(raw):
    """Split a library 'isbn' value into a set of clean 10/13-digit ISBNs."""
    tokens = set()
    for part in re.split(r"[,;\s]+", str(raw)):
        part = re.sub(r"[^0-9Xx]", "", part).upper()
        if len(part) in (10, 13):
            tokens.add(part)
    return tokens


def split_subjects(raw):
    """Split a library 'subjects' string into a set of clean, lowercase subjects."""
    if not isinstance(raw, str):
        return set()
    subjects = set()
    for part in re.split(r"[;,]", raw):
        part = part.split(" -- ")[0].strip().lower()  # drop subdivisions like "-- Fiction"
        if part:
            subjects.add(part)
    return subjects


def extract_year(raw):
    """Pull a 4-digit year out of values like '2013', '2013.' or 'c2013'."""
    match = re.search(r"(1[5-9]\d\d|20\d\d)", str(raw))
    return int(match.group(1)) if match else None


def fetch_library_records(isbns, chunk_size=10, max_workers=6):
    """
    Query the Seattle data for every record whose isbn field contains one of the ISBNs.
    The ISBNs are split into small chunks that are queried in parallel.
    """
    isbns = sorted(isbns)
    chunks = [isbns[i:i + chunk_size] for i in range(0, len(isbns), chunk_size)]

    def query_chunk(chunk):
        where = " OR ".join(f"isbn LIKE '%{isbn}%'" for isbn in chunk)
        params = {
            "$select": "title, creator, isbn, subjects, materialtype, publicationyear",
            "$where": where,
            "$group": "title, creator, isbn, subjects, materialtype, publicationyear",
            "$limit": 5000,
        }
        return cached_query(params)

    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        frames = [f for f in pool.map(query_chunk, chunks) if not f.empty]

    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


def match_library(df):
    """
    Match each book to the Seattle library by ISBN (ISBN13 first, ISBN10 as a backup)
    and add these columns:
        Library Subjects, Library Formats, Library Pub Year, In Library Data
    """
    # ISBNs for each book (Goodreads ISBN13 and ISBN10; isbn_tokens strips the ="..." wrapper)
    isbn_cols = [c for c in ("ISBN13", "ISBN") if c in df.columns]
    book_isbns = []
    for values in zip(*(df[c] for c in isbn_cols)):
        isbns = set()
        for value in values:
            isbns |= isbn_tokens(value)
        book_isbns.append(isbns)

    # Lookup table: ISBN -> which of your books have it (one pass instead of books x records)
    book_by_isbn = {}
    for i, isbns in enumerate(book_isbns):
        for isbn in isbns:
            book_by_isbn.setdefault(isbn, []).append(i)

    all_isbns = set(book_by_isbn)
    records = fetch_library_records(all_isbns) if all_isbns else pd.DataFrame()

    # Collect library info per book
    subjects = [set() for _ in range(len(df))]
    formats = [set() for _ in range(len(df))]
    years = [[] for _ in range(len(df))]
    matched = [False] * len(df)

    if not records.empty:
        for rec in records.to_dict("records"):
            book_indexes = set()
            for isbn in isbn_tokens(rec.get("isbn")):   # exact ISBN match
                book_indexes.update(book_by_isbn.get(isbn, ()))
            if not book_indexes:
                continue

            rec_subjects = split_subjects(rec.get("subjects"))
            rec_format = rec.get("materialtype")
            rec_year = extract_year(rec.get("publicationyear"))
            for i in book_indexes:
                matched[i] = True
                subjects[i] |= rec_subjects
                if isinstance(rec_format, str):
                    formats[i].add(rec_format)
                if rec_year:
                    years[i].append(rec_year)

    return df.assign(**{
        "Library Subjects": ["; ".join(sorted(x)) for x in subjects],
        "Library Formats": ["; ".join(sorted(x)) for x in formats],
        "Library Pub Year": [min(y) if y else None for y in years],
        "In Library Data": matched,
    })


# ---------------------------------------------------------------------------
# Step 4: recommend books from the Seattle library
# ---------------------------------------------------------------------------

# Subjects too generic to say anything about taste. Edit freely.
GENERIC_SUBJECTS = {
    "fiction", "large type books", "audiobooks", "electronic books",
    "juvenile fiction", "juvenile literature", "english language",
}

MAX_YEAR_GAP = 10      # a recommendation must be published within this many years of one of your books
N_TOP_SUBJECTS = 10    # how many of your top subjects we search the library for
CANDIDATE_LIMIT = 1500  # most-checked-out matching books to score (smaller = faster query)


def get_latest_month():
    """Find the latest checkout year and month in the Seattle data (from the notebook)."""
    params = {
        "$select": "checkoutyear, checkoutmonth",
        "$order": "checkoutyear DESC, checkoutmonth DESC",
        "$limit": 1
    }
    df = cached_query(params)
    if df.empty:
        raise ValueError("No checkout data returned.")
    return int(df.iloc[0]["checkoutyear"]), int(df.iloc[0]["checkoutmonth"])


def normalize_title(title):
    """'Twilight (The Twilight Saga, #1)' or 'Twilight / Stephenie Meyer.' -> 'twilight'."""
    title = str(title).split(" / ")[0]
    title = re.sub(r"\s*\(.*?\)\s*$", "", title)   # drop series info in parentheses
    title = title.split(":")[0]                       # drop subtitles
    return re.sub(r"[^a-z0-9]", "", title.lower())


def binding_to_materialtype(binding):
    """Translate a Goodreads Binding into a Seattle MaterialType (None if unknown)."""
    b = str(binding).lower()
    if "audio" in b or "audible" in b:
        return "AUDIOBOOK"
    if "kindle" in b or "ebook" in b or "e-book" in b or "nook" in b:
        return "EBOOK"
    if any(x in b for x in ("hardcover", "paperback", "mass market", "board book", "trade")):
        return "BOOK"
    return None


def build_profile(matched_df):
    """
    Step 4a: build a taste profile from the books that were found in the library.
      - subjects: how many of your books each library subject appears in
      - formats:  how many of your books were each MaterialType (from Goodreads Binding,
                  falling back to the library's formats if the binding is unrecognised)
      - years:    publication years of your books
    """
    books = matched_df[matched_df["In Library Data"]]

    subjects, formats, years = Counter(), Counter(), []
    for _, row in books.iterrows():
        # Subjects (each book counts once per subject)
        book_subjects = {x for x in str(row["Library Subjects"]).split("; ") if x} - GENERIC_SUBJECTS
        subjects.update(book_subjects)

        # Medium
        material = binding_to_materialtype(row["Binding"])
        if material:
            formats[material] += 1
        else:
            formats.update({x for x in str(row["Library Formats"]).split("; ") if x})

        # Publication year (Goodreads' original year is the most reliable)
        year = pd.to_numeric(row["Original Publication Year"], errors="coerce")
        if pd.isna(year):
            year = row["Library Pub Year"]
        if pd.notna(year):
            years.append(int(year))

    return {"n_books": len(books), "subjects": subjects, "formats": formats, "years": years}


def find_candidates(profile, latest_year=None):
    """
    Step 4b: search the Seattle library for books that share your top subjects and
    come in one of your formats. Only recent checkouts are searched, which keeps the
    query fast and the books current.
    """
    top_subjects = [s for s, _ in profile["subjects"].most_common(N_TOP_SUBJECTS)]
    formats = list(profile["formats"])
    if not top_subjects or not formats:
        return pd.DataFrame()

    if latest_year is None:
        latest_year, _ = get_latest_month()

    subject_filter = " OR ".join(
        "upper(subjects) LIKE '%{}%'".format(s.upper().replace("'", "''")) for s in top_subjects
    )
    format_filter = ", ".join("'{}'".format(f.upper()) for f in formats)

    params = {
        "$select": "title, creator, subjects, materialtype, publicationyear, SUM(checkouts) AS total_checkouts",
        "$where": f"({subject_filter}) AND materialtype IN ({format_filter}) AND checkoutyear >= {latest_year - 1}",
        "$group": "title, creator, subjects, materialtype, publicationyear",
        "$order": "total_checkouts DESC",
        "$limit": CANDIDATE_LIMIT,
    }
    candidates = cached_query(params)
    if not candidates.empty:
        candidates["total_checkouts"] = pd.to_numeric(candidates["total_checkouts"])
    return candidates


def recommend_books(matched_df, all_books_df, top_n=10, latest_year=None):
    """
    Step 4c: score the candidates and return the best ones.

    Score = subject score + medium score
      subject score: for each subject a candidate shares with you, add the fraction of
                     your books that have that subject (so common tastes count more)
      medium score:  the fraction of your books that are in the candidate's format
    Candidates must also be published within MAX_YEAR_GAP years of one of your books,
    and books already in your Goodreads export are removed.

    Returns (recommendations DataFrame, profile dict).
    """
    profile = build_profile(matched_df)
    candidates = find_candidates(profile, latest_year)
    if candidates.empty:
        return pd.DataFrame(), profile

    n = profile["n_books"]

    # Publication year: keep books within MAX_YEAR_GAP years of any of your books
    candidates["year"] = candidates["publicationyear"].apply(extract_year)
    candidates = candidates[candidates["year"].notna()]
    if profile["years"]:
        # every year within MAX_YEAR_GAP of one of your books, worked out once
        allowed_years = {
            y for my in profile["years"] for y in range(my - MAX_YEAR_GAP, my + MAX_YEAR_GAP + 1)
        }
        candidates = candidates[candidates["year"].isin(allowed_years)]

    # Subject overlap
    def subject_overlap(raw):
        shared = split_subjects(raw) & set(profile["subjects"])
        return sum(profile["subjects"][x] / n for x in shared), ", ".join(sorted(shared))

    overlap = candidates["subjects"].apply(subject_overlap)
    candidates["subject_score"] = [o[0] for o in overlap]
    candidates["matched_subjects"] = [o[1] for o in overlap]
    candidates = candidates[candidates["subject_score"] > 0]

    # Medium overlap
    candidates["medium_score"] = candidates["materialtype"].apply(
        lambda m: profile["formats"].get(m, 0) / n
    )
    candidates["score"] = candidates["subject_score"] + candidates["medium_score"]

    # Remove books you already have in your export
    already_have = {normalize_title(t) for t in all_books_df["Title"]}
    candidates["main_title"] = candidates["title"].str.split(" / ").str[0].str.rstrip(" ./")
    candidates = candidates[~candidates["main_title"].apply(normalize_title).isin(already_have)]

    # One row per title + format; best score first, popularity breaks ties
    candidates["key"] = candidates["main_title"].apply(normalize_title) + "|" + candidates["materialtype"]
    candidates = (
        candidates.sort_values(["score", "total_checkouts"], ascending=False)
        .drop_duplicates("key")
        .head(top_n)
    )

    recs = pd.DataFrame({
        "Title": candidates["main_title"],
        "Author": candidates["creator"],
        "Format": candidates["materialtype"],
        "Publication Year": candidates["year"].astype(int),
        "Matched Subjects": candidates["matched_subjects"],
        "Subject Score": candidates["subject_score"].round(2),
        "Medium Score": candidates["medium_score"].round(2),
        "Score": candidates["score"].round(2),
        "Checkouts": candidates["total_checkouts"].astype(int),
    }).reset_index(drop=True)
    return recs, profile


# ---------------------------------------------------------------------------
# Run the whole workflow (this is what the dashboard calls)
# ---------------------------------------------------------------------------

_result_cache = {}  # {hash of the uploaded file: (matched books, recommendations, profile)}


def get_recommendations(original_df):
    """
    Prepare the upload, match it to the library, and recommend books.
    Returns (matched books DataFrame, recommendations DataFrame, profile dict).

    Speed-ups:
      - the same upload is only ever processed once per app session
      - the "latest checkout year" lookup runs while the ISBN lookups are running
      - API responses are cached on disk (see cached_query)
    """
    key = hashlib.md5(original_df.to_json().encode()).hexdigest()
    if key in _result_cache:
        return _result_cache[key]

    with ThreadPoolExecutor(max_workers=1) as pool:
        latest_future = pool.submit(get_latest_month)
        matched = match_library(prepare_goodreads(original_df))
        recs, profile = recommend_books(matched, original_df, latest_year=latest_future.result()[0])

    _result_cache[key] = (matched, recs, profile)
    return _result_cache[key]
