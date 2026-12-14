"""
Book recommendations for the ShelfHelp dashboard.

How it works:
  1. prepare_goodreads()  Clean the Goodreads CSV (drop extra columns, unrated and low-rated books).
  2. match_library()      Look up your books in the Seattle library data by ISBN to get their
                          subjects and formats.
  3. build_profile()      Summarize your taste: common subjects, formats and publication years.
  4. find_candidates()    Search the library for books that fit that taste (or a subject you pick).
  5. recommend_books()    Score the candidates, remove books you've read, return the top 10.

Speed: the library table has one row per title per month, so it is too big to search in one
go. Every query covers a single month, and the months are searched at the same time.
"""
import hashlib
import json
import re
import threading
import time
from collections import Counter
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import date
from pathlib import Path

import pandas as pd
import requests

from database_insights import query_spl

# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------

# Cleaning the Goodreads file
COLUMNS_TO_DROP = ["Book Id", "Date Read", "Read Count", "Owned Copies"]
MIN_RATING = 2.5          # books rated below this (and unrated books) are dropped
KEY_COLUMNS = ["Title", "Author", "ISBN13", "My Rating", "Original Publication Year", "Binding"]

# Recommendations
MAX_YEAR_GAP = 10         # recommended books must be published within this many years of one of yours
N_TOP_SUBJECTS = 10       # how many of your top subjects are searched
CANDIDATE_LIMIT = 1500    # most books scored per month searched
GENERIC_SUBJECTS = {      # too common to say anything about taste
    "fiction", "large type books", "audiobooks", "electronic books",
    "juvenile fiction", "juvenile literature", "english language",
}

# Subjects in the dropdown: name -> words to look for in a book's library subjects
SUBJECT_CATEGORIES = {
    "Romance": ["romance", "love stories", "man-woman relationships"],
    "Fantasy": ["fantasy", "magic", "wizards", "dragons"],
    "Historical Fiction": ["historical"],
    "Mystery & Detective": ["mystery", "detective", "murder", "private investigators"],
    "Thriller & Suspense": ["thriller", "suspense", "espionage", "spies"],
    "Science Fiction": ["science fiction", "dystopia", "extraterrestrial", "time travel"],
    "Horror": ["horror", "ghost", "vampires", "haunted"],
    "Young Adult": ["young adult"],
    "Contemporary & Family": ["domestic fiction", "family life", "friendship"],
    "Biography & Memoir": ["biography", "autobiograph", "memoir"],
    "Humor": ["humor", "satire", "comedy"],
    "Graphic Novels": ["graphic novels", "comic"],
    "Self-Help": ["self-help", "self-actualization", "conduct of life"],
}

# Speed
ISBN_MONTHS = 12             # recent months searched for your books
CANDIDATE_MONTHS = 2         # recent months searched for recommendations
LATEST_PROBE_MONTHS = 8      # calendar months checked to find the newest month with data
DATA_LAG_MONTHS = 2          # guess used only if none of those months has data
MAX_WORKERS = 8              # queries run at the same time
ISBNS_PER_QUERY = 40         # ISBNs per query (keeps the request short)
ISBN_STAGE_BUDGET = 30       # seconds to wait for the ISBN lookups, then use what has finished
CANDIDATE_STAGE_BUDGET = 30  # same for the recommendation search
CACHE_DIR = Path(__file__).parent / ".cache"
CACHE_TTL_SECONDS = 24 * 60 * 60   # saved API results are reused for a day


# ---------------------------------------------------------------------------
# Steps 1-2: clean the Goodreads file
# ---------------------------------------------------------------------------

def prepare_goodreads(df):
    """Drop extra columns and unrated/low-rated books, and clean the ISBN13 column."""
    missing = [c for c in KEY_COLUMNS if c not in df.columns]
    if missing:
        raise ValueError(
            f"This doesn't look like a Goodreads export. Missing columns: {', '.join(missing)}"
        )

    df = df.drop(columns=COLUMNS_TO_DROP, errors="ignore")
    df = df[pd.to_numeric(df["My Rating"], errors="coerce") >= MIN_RATING]
    df = df.assign(ISBN13=clean_isbn(df["ISBN13"]))
    return df.reset_index(drop=True)


def clean_isbn(series):
    """Turn Goodreads' ="9781594744426" into 9781594744426."""
    return series.astype(str).str.replace(r'[^0-9Xx]', '', regex=True)


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def isbn_tokens(raw):
    """All the 10- and 13-digit ISBNs in a text value."""
    tokens = set()
    for part in re.split(r"[,;\s]+", str(raw)):
        part = re.sub(r"[^0-9Xx]", "", part).upper()
        if len(part) in (10, 13):
            tokens.add(part)
    return tokens


def split_subjects(raw):
    """A library 'subjects' text -> set of lowercase subjects (keeps the part before ' -- ')."""
    if not isinstance(raw, str):
        return set()
    subjects = set()
    for part in re.split(r"[;,]", raw):
        part = part.split(" -- ")[0].strip().lower()
        if part:
            subjects.add(part)
    return subjects


def extract_year(raw):
    """'2013', '2013.' or 'c2013' -> 2013 (None if there is no year)."""
    match = re.search(r"(1[5-9]\d\d|20\d\d)", str(raw))
    return int(match.group(1)) if match else None


def normalize_title(title):
    """'Twilight (The Twilight Saga, #1)' or 'Twilight / Stephenie Meyer.' -> 'twilight'."""
    title = str(title).split(" / ")[0]
    title = re.sub(r"\s*\(.*?\)\s*$", "", title)   # drop "(series info)"
    title = title.split(":")[0]                       # drop subtitle
    return re.sub(r"[^a-z0-9]", "", title.lower())


def binding_to_materialtype(binding):
    """Goodreads Binding -> library MaterialType (None if unknown)."""
    b = str(binding).lower()
    if "audio" in b or "audible" in b:
        return "AUDIOBOOK"
    if "kindle" in b or "ebook" in b or "e-book" in b or "nook" in b:
        return "EBOOK"
    if any(x in b for x in ("hardcover", "paperback", "mass market", "board book", "trade")):
        return "BOOK"
    return None


# ---------------------------------------------------------------------------
# Talking to the Seattle API
# ---------------------------------------------------------------------------

def cached_query(params, label="query", retries=3):
    """Run a query, reusing a saved copy from the last day. Retries if the API is busy."""
    key = hashlib.md5(json.dumps(params, sort_keys=True).encode()).hexdigest()
    path = CACHE_DIR / f"{key}.pkl"
    if path.exists() and time.time() - path.stat().st_mtime < CACHE_TTL_SECONDS:
        try:
            return pd.read_pickle(path)
        except Exception:
            pass  # unreadable cache file: query again

    start = time.time()
    for attempt in range(1, retries + 1):
        try:
            df = query_spl(params)
            break
        except requests.HTTPError as e:
            busy = e.response is not None and e.response.status_code in (429, 503)
            if not busy or attempt == retries:
                raise
            time.sleep(2 * attempt)
    print(f"[ShelfHelp] {label}: {time.time() - start:.1f}s, {len(df)} rows")

    try:
        CACHE_DIR.mkdir(exist_ok=True)
        df.to_pickle(path)
    except Exception:
        pass  # saving is optional
    return df


def run_with_budget(fn, tasks, budget, max_workers=MAX_WORKERS, label="queries"):
    """
    Run fn(task) for all tasks at the same time and wait up to `budget` seconds.
    Slow ones are left running in the background (their results are saved for next time).
    If nothing has finished by then, wait for the first result. Returns the finished results.
    """
    pool = ThreadPoolExecutor(max_workers=max_workers)
    futures = [pool.submit(fn, task) for task in tasks]
    done, pending = wait(futures, timeout=budget)

    results, errors = [], []

    def collect(finished):
        for future in finished:
            try:
                results.append(future.result())
            except Exception as e:
                errors.append(e)

    collect(done)
    while not results and pending:
        done, pending = wait(pending, return_when=FIRST_COMPLETED)
        collect(done)
    pool.shutdown(wait=False, cancel_futures=True)

    if not results:
        raise errors[0] if errors else ValueError(f"No {label} finished.")
    if pending:
        print(f"[ShelfHelp] {label}: using {len(results)} of {len(futures)} queries "
              f"({len(pending)} slow ones keep running in the background for next time)")
    return results


_latest_month = None
_latest_lock = threading.Lock()


def get_latest_month():
    """
    The newest (year, month) that has checkout data. The library publishes a few months
    late, so the last few calendar months are checked with tiny queries at the same time.
    """
    global _latest_month
    with _latest_lock:
        if _latest_month is not None:
            return _latest_month

        this_month = date.today().year * 12 + date.today().month - 1
        months = [(i // 12, i % 12 + 1) for i in range(this_month, this_month - LATEST_PROBE_MONTHS, -1)]

        def has_data(ym):
            year, month = ym
            params = {
                "$select": "checkoutyear, checkoutmonth",
                "$where": f"checkoutyear={year} AND checkoutmonth={month}",
                "$limit": 1,
            }
            return not cached_query(params, label=f"newest-month check {year}-{month:02d}").empty

        with ThreadPoolExecutor(max_workers=len(months)) as pool:
            found = [ym for ym, ok in zip(months, pool.map(has_data, months)) if ok]

        if found:
            _latest_month = max(found)
        else:  # no data found: guess from the calendar
            guess = this_month - DATA_LAG_MONTHS
            _latest_month = (guess // 12, guess % 12 + 1)
        return _latest_month


def recent_months(count, shift=0):
    """The `count` newest months with data, as (year, month). `shift` goes further back."""
    year, month = get_latest_month()
    newest = year * 12 + month - 1 - shift
    return [((newest - i) // 12, (newest - i) % 12 + 1) for i in range(count)]


# ---------------------------------------------------------------------------
# Step 3: find your books in the library data (by ISBN)
# ---------------------------------------------------------------------------

def fetch_library_records(isbns, max_workers=MAX_WORKERS):
    """Search recent months of library data for these ISBNs (one query per month, in parallel)."""
    isbns = sorted(isbns)
    isbn_groups = [isbns[i:i + ISBNS_PER_QUERY] for i in range(0, len(isbns), ISBNS_PER_QUERY)]

    def query_month(task):
        (year, month), group = task
        isbn_filter = " OR ".join(f"isbn LIKE '%{isbn}%'" for isbn in group)
        columns = "isbn, subjects, materialtype, publicationyear"
        params = {
            "$select": columns,
            "$where": f"checkoutyear={year} AND checkoutmonth={month} AND ({isbn_filter})",
            "$group": columns,
            "$limit": 5000,
        }
        return cached_query(params, label=f"ISBN lookup {year}-{month:02d}")

    # If the newest months are empty, try 3 months further back
    for shift in (0, 3):
        tasks = [(ym, group) for ym in recent_months(ISBN_MONTHS, shift) for group in isbn_groups]
        results = run_with_budget(query_month, tasks, ISBN_STAGE_BUDGET, max_workers, label="ISBN lookups")
        frames = [f for f in results if not f.empty]
        if frames:
            return pd.concat(frames, ignore_index=True).drop_duplicates()

    return pd.DataFrame()


def match_library(df):
    """
    Add what the library knows about each book (matched by ISBN13, or the older ISBN):
    Library Subjects, Library Formats, Library Pub Year, In Library Data.
    """
    # Each book's ISBNs, and a lookup from ISBN -> book
    isbn_cols = [c for c in ("ISBN13", "ISBN") if c in df.columns]
    book_isbns = []
    for values in zip(*(df[c] for c in isbn_cols)):
        isbns = set()
        for value in values:
            isbns |= isbn_tokens(value)
        book_isbns.append(isbns)

    book_by_isbn = {}
    for i, isbns in enumerate(book_isbns):
        for isbn in isbns:
            book_by_isbn.setdefault(isbn, []).append(i)

    records = fetch_library_records(set(book_by_isbn)) if book_by_isbn else pd.DataFrame()

    # Give each book the subjects, formats and years of every library record with its ISBN
    subjects = [set() for _ in range(len(df))]
    formats = [set() for _ in range(len(df))]
    years = [[] for _ in range(len(df))]
    matched = [False] * len(df)

    if not records.empty:
        for rec in records.to_dict("records"):
            book_indexes = set()
            for isbn in isbn_tokens(rec.get("isbn")):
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
# Step 4: your taste profile
# ---------------------------------------------------------------------------

def build_profile(matched_df):
    """
    Summarize the books found in the library:
      subjects - how many of your books have each subject
      formats  - how many of your books are each format (from the Goodreads Binding)
      years    - the publication years of your books
    """
    books = matched_df[matched_df["In Library Data"]]

    subjects, formats, years = Counter(), Counter(), []
    for _, row in books.iterrows():
        subjects.update({x for x in str(row["Library Subjects"]).split("; ") if x} - GENERIC_SUBJECTS)

        material = binding_to_materialtype(row["Binding"])
        if material:
            formats[material] += 1
        else:  # unknown binding: use the formats the library lists
            formats.update({x for x in str(row["Library Formats"]).split("; ") if x})

        year = pd.to_numeric(row["Original Publication Year"], errors="coerce")
        if pd.isna(year):
            year = row["Library Pub Year"]
        if pd.notna(year):
            years.append(int(year))

    return {"n_books": len(books), "subjects": subjects, "formats": formats, "years": years}


# ---------------------------------------------------------------------------
# Step 5: find candidates, score them, return the best
# ---------------------------------------------------------------------------

def find_candidates(profile, latest_year=None, category=None):
    """
    Search recent library checkouts for books to recommend.
      - No category: books sharing your top subjects.
      - With a category: books about that subject.
    Only your formats are searched. Checkouts are added up per book across the months.
    (latest_year is unused; kept so older calls still work.)
    """
    keywords = SUBJECT_CATEGORIES.get(category)
    search_terms = keywords or [s for s, _ in profile["subjects"].most_common(N_TOP_SUBJECTS)]
    formats = list(profile["formats"])
    if not search_terms or (not formats and not keywords):
        return pd.DataFrame()

    subject_filter = " OR ".join(
        "upper(subjects) LIKE '%{}%'".format(t.upper().replace("'", "''")) for t in search_terms
    )
    format_filter = ""
    if formats:
        format_filter = " AND materialtype IN ({})".format(", ".join("'{}'".format(f.upper()) for f in formats))
    columns = ["title", "creator", "subjects", "materialtype", "publicationyear"]

    def query_month(ym):
        year, month = ym
        params = {
            "$select": ", ".join(columns) + ", SUM(checkouts) AS total_checkouts",
            "$where": f"checkoutyear={year} AND checkoutmonth={month} AND ({subject_filter}){format_filter}",
            "$group": ", ".join(columns),
            "$order": "total_checkouts DESC",
            "$limit": CANDIDATE_LIMIT,
        }
        return cached_query(params, label=f"candidate search {year}-{month:02d}")

    # If the newest months are empty, try further back
    for shift in (0, 3, 6):
        results = run_with_budget(
            query_month, recent_months(CANDIDATE_MONTHS, shift),
            CANDIDATE_STAGE_BUDGET, CANDIDATE_MONTHS, label="candidate searches",
        )
        frames = [f for f in results if not f.empty]
        if frames:
            candidates = pd.concat(frames, ignore_index=True)
            candidates["total_checkouts"] = pd.to_numeric(candidates["total_checkouts"])
            return (
                candidates.groupby(columns, as_index=False, dropna=False)["total_checkouts"].sum()
                .sort_values("total_checkouts", ascending=False)
                .head(CANDIDATE_LIMIT)
                .reset_index(drop=True)
            )

    return pd.DataFrame()


def recommend_books(matched_df, all_books_df, top_n=10, latest_year=None, category=None):
    """
    Return (recommendations, profile).

    Score = subject score + medium score
      subject score: for each subject shared with your books, add the share of your books that have it
      medium score:  the share of your books that are in the candidate's format
    Kept: books published within MAX_YEAR_GAP years of one of yours, and not already in your export.
    Without a category a book must share a subject with you; with one, it may share none.
    (latest_year is unused; kept so older calls still work.)
    """
    profile = build_profile(matched_df)
    keywords = SUBJECT_CATEGORIES.get(category)
    candidates = find_candidates(profile, latest_year, category)
    if candidates.empty:
        return pd.DataFrame(), profile

    n = max(profile["n_books"], 1)

    # Publication year
    candidates["year"] = candidates["publicationyear"].apply(extract_year)
    candidates = candidates[candidates["year"].notna()]
    if profile["years"]:
        allowed_years = {y for my in profile["years"] for y in range(my - MAX_YEAR_GAP, my + MAX_YEAR_GAP + 1)}
        candidates = candidates[candidates["year"].isin(allowed_years)]

    # Subject overlap (and, with a category, the subjects that matched it)
    def subject_overlap(raw):
        subjects = split_subjects(raw)
        shared = subjects & set(profile["subjects"])
        in_category = {s for s in subjects if any(k in s for k in keywords)} if keywords else set()
        return sum(profile["subjects"][x] / n for x in shared), ", ".join(sorted(shared | in_category))

    overlap = candidates["subjects"].apply(subject_overlap)
    candidates["subject_score"] = [o[0] for o in overlap]
    candidates["matched_subjects"] = [o[1] for o in overlap]
    if not keywords:
        candidates = candidates[candidates["subject_score"] > 0]

    # Medium overlap and total score
    candidates["medium_score"] = candidates["materialtype"].apply(lambda m: profile["formats"].get(m, 0) / n)
    candidates["score"] = candidates["subject_score"] + candidates["medium_score"]

    # Remove books already in your export
    already_have = {normalize_title(t) for t in all_books_df["Title"]}
    candidates["main_title"] = candidates["title"].str.split(" / ").str[0].str.rstrip(" ./")
    candidates = candidates[~candidates["main_title"].apply(normalize_title).isin(already_have)]

    # One row per title + format; best score first, most checkouts breaks ties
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
# All steps together
# ---------------------------------------------------------------------------

_result_cache = {}  # upload -> (matched books, recommendations, profile), so each upload runs once


def get_recommendations(original_df):
    """Run every step for an uploaded Goodreads file. Returns (matched books, recommendations, profile)."""
    key = hashlib.md5(original_df.to_json().encode()).hexdigest()
    if key in _result_cache:
        return _result_cache[key]

    start = time.time()
    matched = match_library(prepare_goodreads(original_df))
    recs, profile = recommend_books(matched, original_df)
    print(f"[ShelfHelp] recommendations ready in {time.time() - start:.1f}s")

    _result_cache[key] = (matched, recs, profile)
    return _result_cache[key]
