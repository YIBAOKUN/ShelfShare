"""
ShelfShare - Step 3 / Part B: prepare and insert records.

Reads the real data sets, preprocesses them to fit the relational schema,
generates realistic random data for the attributes no data set covers, and
inserts everything with SQL INSERT statements.

Usage (after creating the tables with sql/01_schema.sql):
    python app/loader.py                 # load into an empty database
    python app/loader.py --reset         # drop + recreate the schema first, then load
    python app/loader.py --members 10000 # number of Goodreads users to keep as members

The loader is meant to run once. If the Book table already has rows it stops,
unless --reset is given.
"""
import argparse
import os
import ast
import random
import re
import sys
import time
from bisect import insort
from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pandas as pd

from auth import hash_password
from db import ROOT, connect, https_open
from fetch_covers import load_cached
import names

# Demo password chosen by the team: the default password of every member and every staff member in
# the data set. New members choose their own password in the GUI.
DEMO_PASSWORD = "123456"
BULK_HASH_ITERATIONS = 10_000

DATA = Path(os.environ.get("SHELFSHARE_DATA_DIR", Path(ROOT) / "data"))
SQL = Path(ROOT) / "sql"

GOODBOOKS_URL = "https://raw.githubusercontent.com/zygmuntz/goodbooks-10k/master/"
ENRICHED_URL = "https://raw.githubusercontent.com/malcolmosh/goodbooks-10k-extended/master/books_enriched.csv"
CHICAGO_URL = "https://data.cityofchicago.org/api/views/x8fc-8rcq/rows.csv?accessType=DOWNLOAD"

FILES = {
    "books": DATA / "books.csv",                       # goodbooks-10k
    "ratings": DATA / "ratings.csv",                   # goodbooks-10k
    "to_read": DATA / "to_read.csv",                   # goodbooks-10k
    "enriched": DATA / "books_enriched.csv",           # goodbooks-10k-extended
    "kaggle": DATA / "goodreads_books_kaggle.csv",     # Kaggle jealousleopard/goodreadsbooks (books.csv renamed)
    "openlibrary": DATA / "openlibrary_publishers.csv",  # produced by app/fetch_publishers.py
    "chicago": DATA / "chicago_libraries.csv",         # City of Chicago data portal
}

ACTIVITY_START = date(2020, 1, 1)   # reviews and want-to-read entries start here
LOAN_START = date(2022, 1, 1)       # circulation history starts here
BATCH = 5000


def log(msg):
    print(f"[{datetime.now():%H:%M:%S}] {msg}", flush=True)


def rand_date(rng, start, end):
    if end <= start:
        return start
    return start + timedelta(days=rng.randint(0, (end - start).days))


# ---------------------------------------------------------------------------
# Reading and preprocessing the real data
# ---------------------------------------------------------------------------
def ensure_downloads():
    """goodbooks files are downloaded automatically when they are missing."""
    import shutil
    DATA.mkdir(exist_ok=True)
    todo = [(FILES[k], GOODBOOKS_URL + FILES[k].name) for k in ("books", "ratings", "to_read")]
    todo.append((FILES["enriched"], ENRICHED_URL))
    todo.append((FILES["chicago"], CHICAGO_URL))
    for path, url in todo:
        if not path.exists():
            log(f"Downloading {path.name} ...")
            try:
                with https_open(url, timeout=300) as resp, open(path, "wb") as out:
                    shutil.copyfileobj(resp, out)
            except Exception as exc:  # noqa: BLE001
                sys.exit(f"Could not download {url}: {exc}\nDownload it by hand into {path}.")


def isbn10_to_13(raw):
    """Pad, validate (ISBN-10 check digit) and convert to ISBN-13. Returns None if invalid."""
    if raw is None or (isinstance(raw, float) and pd.isna(raw)):
        return None
    s = str(raw).strip().upper()
    if not re.fullmatch(r"[0-9]{1,9}[0-9X]", s):
        return None
    s = s.zfill(10)
    total = sum((10 - i) * (10 if c == "X" else int(c)) for i, c in enumerate(s))
    if "X" in s[:9] or total % 11 != 0:
        return None
    core = "978" + s[:9]
    check = (10 - sum((1 if i % 2 == 0 else 3) * int(c) for i, c in enumerate(core)) % 10) % 10
    return core + str(check)


def normalize_language(code):
    if code is None or (isinstance(code, float) and pd.isna(code)):
        return None
    code = str(code).strip()
    if code.startswith("en"):
        return "eng"
    return code or None


def load_publishers():
    """ISBN-13 -> publisher name, from Kaggle (source 3) then Open Library (source 4)."""
    mapping = {}
    if FILES["kaggle"].exists():
        kg = pd.read_csv(FILES["kaggle"], dtype=str, on_bad_lines="skip")
        kg.columns = [c.strip() for c in kg.columns]
        for isbn13, isbn10, pub in zip(kg["isbn13"], kg["isbn"], kg["publisher"]):
            if not isinstance(pub, str) or not pub.strip():
                continue
            if isinstance(isbn13, str) and re.fullmatch(r"97[89][0-9]{10}", isbn13.strip()):
                mapping.setdefault(isbn13.strip(), pub.strip())
            alt = isbn10_to_13(isbn10)
            if alt:
                mapping.setdefault(alt, pub.strip())
        log(f"Kaggle editions with a publisher: {len(mapping):,}")
    else:
        log(f"WARNING: {FILES['kaggle'].name} not found; only Open Library publishers will be used.")
    if FILES["openlibrary"].exists():
        ol = pd.read_csv(FILES["openlibrary"], dtype=str)
        added = 0
        for isbn13, pub in zip(ol["isbn13"], ol["publisher"]):
            if isinstance(pub, str) and pub.strip() and isbn13 not in mapping:
                mapping[isbn13] = pub.strip()
                added += 1
        log(f"Open Library publishers added: {added:,}")
    return mapping


def prepare_books():
    books = pd.read_csv(FILES["books"], dtype={"isbn": str})
    enriched = pd.read_csv(FILES["enriched"], dtype={"isbn": str})
    enriched = enriched.set_index("book_id")
    stats = {"books.csv rows": len(books)}

    books["isbn13"] = books["isbn"].map(isbn10_to_13)
    books = books[books["isbn13"].notna()]
    books = books.drop_duplicates("isbn13")
    stats["valid ISBN"] = len(books)

    books = books[books["original_publication_year"].notna()].copy()
    books["pub_year"] = books["original_publication_year"].astype(int)
    stats["with publication year"] = len(books)

    lang = books["language_code"].map(normalize_language)
    fill = books["book_id"].map(enriched["language_code"]).map(normalize_language)
    books["language"] = lang.fillna(fill)
    books = books[books["language"].notna()]
    stats["with language"] = len(books)

    publishers = load_publishers()
    books["publisher"] = books["isbn13"].map(publishers)
    missing = books[books["publisher"].isna()]
    missing[["book_id", "isbn13", "title"]].to_csv(DATA / "books_without_publisher.csv", index=False)
    books = books[books["publisher"].notna()].copy()
    stats["with publisher (kept)"] = len(books)

    books["genres"] = books["book_id"].map(enriched["genres"])
    for k, v in stats.items():
        log(f"  {k:<24} {v:>6,}")
    return books


def parse_list(value):
    if not isinstance(value, str):
        return []
    try:
        out = ast.literal_eval(value)
        return [str(x).strip() for x in out if str(x).strip()]
    except (ValueError, SyntaxError):
        return []


# ---- Chicago library hours ------------------------------------------------
DAY_INDEX = {"mon": 1, "tue": 2, "wed": 3, "thu": 4, "fri": 5, "sat": 6, "sun": 7}


def _parse_clock(token, is_close):
    token = token.strip().lower().replace(".", "")
    if token.startswith("noon"):
        return "12:00:00"
    m = re.match(r"(\d{1,2})(?::(\d{2}))?\s*(am|pm|a|p)?", token)
    if not m:
        return None
    h, mins, ampm = int(m.group(1)), int(m.group(2) or 0), m.group(3)
    if ampm in ("pm", "p") and h < 12:
        h += 12
    elif ampm is None:
        # Library hours are written without am/pm: 9-11 are mornings; 1-8 are afternoons/evenings.
        if h <= 8 or (is_close and h < 12):
            h += 12
    return f"{h:02d}:{mins:02d}:00"


def _parse_days(text):
    text = text.lower()
    days = set()
    for part in re.split(r"&|,|and", text):
        part = part.strip()
        rng = re.split(r"\s*[-–]\s*|\s+to\s+|\s+through\s+", part)
        found = [DAY_INDEX[p.strip()[:3]] for p in rng if p.strip()[:3] in DAY_INDEX]
        if len(found) == 2 and len(rng) == 2:
            a, b = found
            days.update(range(a, b + 1) if a <= b else list(range(a, 8)) + list(range(1, b + 1)))
        else:
            days.update(found)
    return days


def parse_hours(text):
    """'Mon. & Wed., Noon-8; Tue. & Thu., 10-6; Fri. & Sat., 9-5; Sun., Closed' -> {day: (open, close)}"""
    result = {d: (None, None) for d in range(1, 8)}
    if not isinstance(text, str):
        return None
    ok = False
    # Some source rows miss the ';' between segments ("10-6 Fri. & Sat., 9-5"): add it back.
    text = re.sub(r"(\d)\s+(?=(?:mon|tue|wed|thu|fri|sat|sun))", r"\1; ", text, flags=re.I)
    for seg in re.split(r";|\n", text):
        seg = seg.strip()
        if not seg:
            continue
        m = re.match(r"^([A-Za-z.&,\s-]+?)[,:]?\s+((?:closed)|(?:[\dNn][^-–]*[-–]\s*[\dNn].*))$", seg, re.I)
        if not m:
            continue
        days = _parse_days(m.group(1))
        span = m.group(2).strip()
        if not days:
            continue
        if span.lower().startswith("closed"):
            for d in days:
                result[d] = (None, None)
            ok = True
            continue
        a, b = re.split(r"\s*[-–]\s*", span, maxsplit=1)
        o, c = _parse_clock(a, False), _parse_clock(b, True)
        if o and c and o < c:
            for d in days:
                result[d] = (o, c)
            ok = True
    return result if ok else None


DEFAULT_HOURS = {1: ("10:00:00", "18:00:00"), 2: ("12:00:00", "20:00:00"), 3: ("10:00:00", "18:00:00"),
                 4: ("12:00:00", "20:00:00"), 5: ("09:00:00", "17:00:00"), 6: ("09:00:00", "17:00:00"),
                 7: (None, None)}


def prepare_branches():
    df = pd.read_csv(FILES["chicago"], dtype=str)
    df.columns = [c.strip().upper() for c in df.columns]
    name_col = next(c for c in df.columns if c.startswith("NAME") or c.startswith("BRANCH"))
    hours_col = next(c for c in df.columns if "HOURS" in c)
    branches, hours, fallback = [], [], 0
    for _, row in df.sort_values(name_col).iterrows():
        bid = len(branches) + 1
        zip5 = re.sub(r"\D", "", str(row.get("ZIP", "")))[:5].zfill(5)
        phone_digits = re.sub(r"\D", "", str(row.get("PHONE", "")))[-10:]
        phone = f"({phone_digits[:3]}) {phone_digits[3:6]}-{phone_digits[6:]}" if len(phone_digits) == 10 else "(312) 747-4300"
        branches.append((bid, str(row[name_col]).strip()[:100], str(row["ADDRESS"]).strip()[:150],
                         str(row.get("CITY", "Chicago")).strip().title()[:60],
                         str(row.get("STATE", "IL")).strip()[:2].upper(), zip5, phone))
        parsed = parse_hours(row[hours_col])
        if parsed is None:
            parsed, fallback = DEFAULT_HOURS, fallback + 1
        for d in range(1, 8):
            hours.append((bid, d, *parsed[d]))
    log(f"Branches: {len(branches)} (hours text could not be parsed for {fallback})")
    return branches, hours


# ---------------------------------------------------------------------------
# Database helpers
# ---------------------------------------------------------------------------
def insert_many(conn, table, columns, rows):
    if not rows:
        return
    cols = ", ".join(columns)
    marks = ", ".join(["%s"] * len(columns))
    sql = f"INSERT INTO {table} ({cols}) VALUES ({marks})"
    cur = conn.cursor()
    t0 = time.time()
    for i in range(0, len(rows), BATCH):
        cur.executemany(sql, rows[i:i + BATCH])
    conn.commit()
    cur.close()
    log(f"  {table:<16} {len(rows):>10,} rows  ({time.time() - t0:5.1f}s)")


def run_sql_file(conn, path):
    """Runs a .sql file, honouring DELIMITER lines (used for triggers)."""
    cur = conn.cursor()
    delim = ";"
    buf = []
    for line in Path(path).read_text().splitlines():
        stripped = line.strip()
        if stripped.upper().startswith("DELIMITER"):
            delim = stripped.split()[1]
            continue
        if stripped.startswith("--") and not buf:
            continue
        buf.append(line)
        if stripped.endswith(delim):
            stmt = "\n".join(buf).rstrip()[: -len(delim)].strip()
            buf = []
            if stmt:
                cur.execute(stmt)
                if cur.with_rows:
                    cur.fetchall()
    conn.commit()
    cur.close()


# ---------------------------------------------------------------------------
# Main load
# ---------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--reset", action="store_true", help="drop and recreate the schema before loading")
    ap.add_argument("--members", type=int, default=10000, help="number of Goodreads users to keep (default 10000)")
    ap.add_argument("--seed", type=int, default=53001)
    ap.add_argument("--today", type=str, default=None, help="pretend today is YYYY-MM-DD (default: real date)")
    args = ap.parse_args()

    rng = random.Random(args.seed)
    today = date.fromisoformat(args.today) if args.today else date.today()
    t_start = time.time()

    ensure_downloads()

    if args.reset:
        log("Recreating schema from sql/01_schema.sql ...")
        c0 = connect(with_database=False)
        run_sql_file(c0, SQL / "01_schema.sql")
        c0.close()

    conn = connect()
    cur = conn.cursor()
    cur.execute("SELECT COUNT(*) FROM Book")
    if cur.fetchone()[0] > 0:
        sys.exit("The database already has data. Run with --reset to start over.")
    cur.execute("SET SESSION unique_checks = 0")
    cur.close()

    # ---------------- Books, authors, publishers, genres (real) ----------------
    log("Preparing books ...")
    books = prepare_books()
    pub_ids, publisher_rows = {}, []
    for p in books["publisher"]:
        key = p.lower()
        if key not in pub_ids:
            pub_ids[key] = len(pub_ids) + 1
            publisher_rows.append((pub_ids[key], p[:150]))

    author_ids, author_rows, writes_rows = {}, [], []
    genre_ids, genre_rows, class_rows = {}, [], []
    book_rows = []
    for b in books.itertuples(index=False):
        book_rows.append((int(b.book_id), b.isbn13, str(b.title)[:255], int(b.pub_year), b.language,
                          str(b.image_url)[:255], pub_ids[b.publisher.lower()]))
        seen = set()
        for order, name in enumerate([a.strip() for a in str(b.authors).split(",") if a.strip()], 1):
            if name in seen:
                continue
            seen.add(name)
            if name not in author_ids:
                author_ids[name] = len(author_ids) + 1
                author_rows.append((author_ids[name], name[:100]))
            writes_rows.append((int(b.book_id), author_ids[name], len(seen)))
        for g in parse_list(b.genres):
            g = g.lower()
            if g == "books":
                continue
            if g not in genre_ids:
                genre_ids[g] = len(genre_ids) + 1
                genre_rows.append((genre_ids[g], g))
            class_rows.append((int(b.book_id), genre_ids[g]))
    class_rows = list(dict.fromkeys(class_rows))
    book_ids = set(int(x) for x in books["book_id"])
    pub_year = dict(zip(books["book_id"].astype(int), books["pub_year"]))
    popularity = dict(zip(books["book_id"].astype(int), books["ratings_count"]))

    log("Inserting catalog ...")
    insert_many(conn, "Publisher", ["publisher_id", "name"], publisher_rows)
    insert_many(conn, "Author", ["author_id", "name"], author_rows)
    insert_many(conn, "Genre", ["genre_id", "name"], genre_rows)
    insert_many(conn, "Book", ["book_id", "isbn13", "title", "pub_year", "language", "cover_url", "publisher_id"], book_rows)
    insert_many(conn, "Writes", ["book_id", "author_id", "author_order"], writes_rows)
    insert_many(conn, "Classified_As", ["book_id", "genre_id"], class_rows)

    # ---------------- Membership types (defined by us) ----------------
    types = [  # type_id, name, max_loans, loan_days, daily_fee
        (1, "Standard", 5, 21, Decimal("0.25")),
        (2, "Student", 8, 28, Decimal("0.10")),
        (3, "Senior", 6, 28, Decimal("0.10")),
        (4, "Child", 3, 14, Decimal("0.05")),
    ]
    type_info = {t[0]: t for t in types}
    insert_many(conn, "Membership_Type", ["type_id", "type_name", "max_loans", "loan_days", "daily_fee"], types)

    # ---------------- Branches and hours (real, Chicago Public Library) ----------------
    branches, hours = prepare_branches()
    branch_ids = [b[0] for b in branches]
    insert_many(conn, "Branch", ["branch_id", "name", "street", "city", "state", "zip", "phone"], branches)
    insert_many(conn, "Branch_Hours", ["branch_id", "day_of_week", "open_time", "close_time"], hours)

    # ---------------- Staff (generated) ----------------
    staff_rows, librarian_rows, admin_rows = [], [], []
    librarians_at = defaultdict(list)
    used_emails = set()

    def person(domain, uid):
        fn, ln = rng.choice(names.FIRST), rng.choice(names.LAST)
        email = f"{fn}.{ln}.{uid}@{domain}".lower().replace("'", "").replace(" ", "")
        used_emails.add(email)
        phone = f"({rng.choice(['312', '773', '872'])}) {rng.randint(200, 999)}-{rng.randint(0, 9999):04d}"
        return fn, ln, email, phone

    sid = 0
    for bid in branch_ids:
        for _ in range(rng.randint(5, 9)):
            sid += 1
            fn, ln, email, phone = person("shelfshare.org", sid)
            staff_rows.append((sid, fn, ln, email, phone, rand_date(rng, date(1995, 1, 1), date(2021, 6, 30))))
            librarian_rows.append((sid, bid))
            librarians_at[bid].append(sid)
    for _ in range(8):
        sid += 1
        fn, ln, email, phone = person("shelfshare.org", sid)
        staff_rows.append((sid, fn, ln, email, phone, rand_date(rng, date(2005, 1, 1), date(2019, 12, 31))))
        admin_rows.append((sid,))
    admin_ids = [a[0] for a in admin_rows]
    insert_many(conn, "Staff", ["staff_id", "first_name", "last_name", "email", "phone", "hire_date"], staff_rows)
    insert_many(conn, "Librarian", ["staff_id", "branch_id"], librarian_rows)
    insert_many(conn, "Admin", ["staff_id"], admin_rows)

    # Backfill each branch's manager (a librarian of that branch), then make manager_id NOT NULL.
    cur = conn.cursor()
    manager_rows = [(rng.choice(librarians_at[b]), b) for b in branch_ids]
    cur.executemany("UPDATE Branch SET manager_id = %s WHERE branch_id = %s", manager_rows)
    cur.execute("ALTER TABLE Branch MODIFY manager_id INT NOT NULL")
    log("  Branch managers assigned; Branch.manager_id is now NOT NULL")

    # GUI sign-in accounts for every staff member, so each librarian works at their own branch. The
    # username is the part of the staff email before the @ (staff sign in with either one), except two
    # short names for the demo: 'librarian' (the manager of the first branch) and 'admin'. Only a
    # salted hash of the password is stored; like the members, fewer hash iterations keep the load fast.
    short = {manager_rows[0][0]: "librarian", admin_ids[0]: "admin"}
    accounts = [(short.get(row[0], row[3].split("@")[0]), hash_password(DEMO_PASSWORD, BULK_HASH_ITERATIONS),
                 row[0]) for row in staff_rows]
    cur.executemany("UPDATE Staff SET username = %s, password_hash = %s WHERE staff_id = %s", accounts)
    conn.commit()
    cur.close()
    log(f"  Staff accounts: {len(accounts):,} (staff email or username + the default password); "
        f"'librarian' = staff {manager_rows[0][0]}, 'admin' = staff {admin_ids[0]}")

    # ---------------- Members (real user ids, generated attributes) ----------------
    log("Reading ratings and to-read lists ...")
    ratings = pd.read_csv(FILES["ratings"])
    to_read = pd.read_csv(FILES["to_read"])
    ratings = ratings[ratings["book_id"].isin(book_ids)].drop_duplicates(["user_id", "book_id"])
    all_users = sorted(int(u) for u in ratings["user_id"].unique())
    chosen = sorted(rng.sample(all_users, min(args.members, len(all_users))))
    chosen_set = set(chosen)
    ratings = ratings[ratings["user_id"].isin(chosen_set)].reset_index(drop=True)

    member_rows, member_type, member_branch = [], {}, {}
    for uid in chosen:
        fn, ln, email, phone = person("example.com", uid)
        t = rng.choices([1, 2, 3, 4], weights=[60, 22, 13, 5])[0]
        hb = rng.choice(branch_ids)
        member_type[uid], member_branch[uid] = t, hb
        member_rows.append((int(uid), fn, ln, email, phone, rand_date(rng, date(2012, 1, 1), date(2019, 12, 31)), hb, t))
    members_by_branch = defaultdict(list)
    for uid, hb in member_branch.items():
        members_by_branch[hb].append(uid)
    # Every member from the data set signs in with their email and the default password. Each
    # gets their own salt; fewer hash iterations than for new accounts keep the load fast.
    t_hash = time.time()
    member_hashes = [hash_password(DEMO_PASSWORD, BULK_HASH_ITERATIONS) for _ in member_rows]
    log(f"  hashed the default password for {len(member_hashes):,} members ({time.time() - t_hash:.1f}s)")
    insert_many(conn, "Member", ["member_id", "first_name", "last_name", "email", "phone", "join_date",
                                 "home_branch_id", "type_id", "password_hash"],
                [row + (h,) for row, h in zip(member_rows, member_hashes)])

    # ---------------- Copies (generated) ----------------
    ranked = sorted(book_ids, key=lambda b: -popularity[b])
    rank = {b: i for i, b in enumerate(ranked)}
    copy_rows, copies_of = [], defaultdict(list)
    copy_info = {}  # copy_id -> (book, branch, acquired)
    cid = 0
    for b in ranked:
        r = rank[b]
        n = rng.randint(4, 10) if r < 500 else rng.randint(2, 4) if r < 2500 else rng.choice([0, 1, 1, 2])
        for _ in range(n):
            cid += 1
            br = rng.choice(branch_ids)
            acq = rand_date(rng, max(date(2005, 1, 1), date(max(int(pub_year[b]), 1), 1, 1)), date(2021, 12, 31))
            copy_info[cid] = [b, br, acq, "active"]
            copies_of[b].append(cid)

    # ---------------- Loans and fines (generated, chronologically consistent) ----------------
    log("Generating loans ...")
    reviewers_of = defaultdict(list)
    for u, b in zip(ratings["user_id"], ratings["book_id"]):
        reviewers_of[int(b)].append(int(u))

    slots = []  # (checkout_date, copy_id)
    copy_end = {}
    for c, (b, br, acq, _) in copy_info.items():
        r = rank[b]
        gap_hi = 12 if r < 500 else 75 if r < 2500 else 260
        t = max(acq, LOAN_START) + timedelta(days=rng.randint(0, gap_hi))
        while t <= today:
            slots.append((t, c))
            t += timedelta(days=rng.randint(20, 40) + rng.randint(0, gap_hi))
    slots.sort()

    member_open = defaultdict(list)   # member -> sorted list of return dates (date.max = not returned)
    copy_busy_until = {}
    loans, fines, first_return = [], [], {}
    lid = 0
    for checkout, c in slots:
        b, br, acq, cond = copy_info[c]
        if cond != "active" or copy_busy_until.get(c, date.min) >= checkout:
            continue
        # choose a member: often someone who later reviewed the book, otherwise a local member
        mem = None
        for _ in range(6):
            pool = reviewers_of.get(b) if rng.random() < 0.6 and reviewers_of.get(b) else \
                members_by_branch[br] if rng.random() < 0.7 and members_by_branch[br] else chosen
            cand = rng.choice(pool)
            lst = member_open[cand]
            while lst and lst[0] < checkout:   # drop loans already returned
                lst.pop(0)
            if len(lst) < type_info[member_type[cand]][2]:
                mem = cand
                break
        if mem is None:
            continue
        _, _, max_loans, loan_days, fee = type_info[member_type[mem]]
        due = checkout + timedelta(days=loan_days)
        roll = rng.random()
        outcome = "ok"
        if roll < 0.004:
            outcome, ret = "lost", due + timedelta(days=30)
        elif roll < 0.010:
            outcome, ret = "damaged", checkout + timedelta(days=rng.randint(3, loan_days))
        elif roll < 0.13:
            ret = due + timedelta(days=rng.randint(1, 35))
        else:
            ret = checkout + timedelta(days=rng.randint(2, loan_days))
        if ret > today:          # not returned yet: open loan (overdue if due < today)
            ret_val = None
            outcome = "ok"
        else:
            ret_val = ret
        lid += 1
        lib = rng.choice(librarians_at[br])
        loans.append((lid, c, mem, lib, checkout, due, ret_val))
        insort(member_open[mem], ret_val or date.max)
        copy_busy_until[c] = ret_val or date.max
        first_return.setdefault((mem, b), ret_val or checkout)
        n_f = 0
        if ret_val and ret_val > due and fee > 0:
            n_f += 1
            amount = min(fee * (ret_val - due).days, Decimal("30.00"))
            fines.append([lid, n_f, amount, "late", ret_val])
        if outcome in ("lost", "damaged"):
            n_f += 1
            amount = Decimal(rng.randint(2000, 4500) if outcome == "lost" else rng.randint(500, 2500)) / 100
            fines.append([lid, n_f, amount, outcome, ret_val])
            copy_info[c][3] = outcome
            copy_busy_until[c] = date.max

    for c, (b, br, acq, cond) in copy_info.items():
        bc = f"31{br:03d}{c:07d}"
        copy_rows.append((c, bc, b, br, acq, cond))
        copies_of[b]  # keep defaultdict populated
    insert_many(conn, "Copy", ["copy_id", "barcode", "book_id", "branch_id", "acquired_date", "condition_status"], copy_rows)
    insert_many(conn, "Loan", ["loan_id", "copy_id", "member_id", "librarian_id", "checkout_date", "due_date",
                               "return_date"], loans)
    fine_rows = []
    for lid_, n, amount, reason, issued in fines:
        paid = None
        if rng.random() < 0.72:
            paid = min(issued + timedelta(days=rng.randint(0, 30)), today)
        fine_rows.append((lid_, n, amount, reason, issued, paid))
    insert_many(conn, "Fine", ["loan_id", "fine_number", "amount", "reason", "issued_date", "paid_date"], fine_rows)

    open_copies = {l[1] for l in loans if l[6] is None}

    # ---------------- Holds (generated) ----------------
    log("Generating holds ...")
    hold_rows, assign_rows = [], []
    hid = 0
    copies_at = defaultdict(list)  # (book, branch) -> copies
    for c, (b, br, _, cond) in copy_info.items():
        copies_at[(b, br)].append(c)
    keys = list(copies_at.keys())
    active_hold_keys = set()

    def placed(d0, d1):
        d = rand_date(rng, d0, d1)
        return datetime(d.year, d.month, d.day, rng.randint(9, 20), rng.randint(0, 59), rng.randint(0, 59))

    # historical holds (picked up / cancelled / expired)
    for _ in range(20000):
        b, br = rng.choice(keys)
        hid += 1
        status = rng.choices(["picked_up", "cancelled", "expired"], weights=[72, 14, 14])[0]
        hold_rows.append((hid, rng.choice(chosen), b, br, placed(LOAN_START, today - timedelta(days=45)), status))
        if status != "cancelled" or rng.random() < 0.3:
            assign_rows.append((hid, rng.choice(copies_at[(b, br)])))
    # ready holds: copy active, not on an open loan, not assigned to another ready hold
    reserved = set()
    for b, br in rng.sample(keys, 3000):
        free = [c for c in copies_at[(b, br)] if copy_info[c][3] == "active" and c not in open_copies and c not in reserved]
        if not free or len(assign_rows) and rng.random() < 0.85:
            continue
        hid += 1
        c = rng.choice(free)
        reserved.add(c)
        hold_rows.append((hid, rng.choice(chosen), b, br, placed(today - timedelta(days=7), today), "ready"))
        assign_rows.append((hid, c))
        active_hold_keys.add((b, br))
    # waiting holds: long queues for popular books
    for b in ranked[:150]:
        branches_b = sorted({copy_info[c][1] for c in copies_of[b]})
        for br in rng.sample(branch_ids, 3) + branches_b[:2]:
            for _ in range(rng.randint(2, 14)):
                hid += 1
                hold_rows.append((hid, rng.choice(chosen), b, br, placed(today - timedelta(days=60), today), "waiting"))
    insert_many(conn, "`Hold`", ["hold_id", "member_id", "book_id", "pickup_branch_id", "placed_at", "status"], hold_rows)
    insert_many(conn, "Hold_Assignment", ["hold_id", "copy_id"], assign_rows)

    # ---------------- Reviews (real member/book/rating; generated text, dates, hiding) ----------------
    log("Generating review details ...")
    review_rows, review_meta = [], []
    for rid, (u, b, rating) in enumerate(zip(ratings["user_id"], ratings["book_id"], ratings["rating"]), 1):
        u, b, rating = int(u), int(b), int(rating)
        borrowed = first_return.get((u, b))
        if borrowed and borrowed <= today:
            rdate = min(borrowed + timedelta(days=rng.randint(0, 30)), today)
        else:
            rdate = rand_date(rng, ACTIVITY_START, today)
        text = names.review_text(rng, rating) if rng.random() < 0.3 else None
        hidden_by = hidden_date = None
        if text and rating <= 2 and rng.random() < 0.06:
            hidden_by = rng.choice(admin_ids)
            hidden_date = min(rdate + timedelta(days=rng.randint(1, 20)), today)
        review_rows.append((rid, u, b, rating, text, rdate, hidden_by, hidden_date))
        if text:
            review_meta.append((rid, u, b, rdate))
    insert_many(conn, "Review", ["review_id", "member_id", "book_id", "rating", "review_text", "review_date",
                                 "hidden_by", "hidden_date"], review_rows)

    # ---------------- Finds_Helpful (generated) ----------------
    helpful, seen = [], set()
    weights = [1.0 + popularity[b] / 200000 for (_, _, b, _) in review_meta]
    for rid, author, b, rdate in rng.choices(review_meta, weights=weights, k=120000):
        for _ in range(rng.randint(1, 4)):
            m = rng.choice(chosen)
            if m == author or (m, rid) in seen:
                continue
            seen.add((m, rid))
            helpful.append((m, rid, rand_date(rng, rdate, today)))
    insert_many(conn, "Finds_Helpful", ["member_id", "review_id", "marked_date"], helpful)

    # ---------------- Wants_To_Read (real pairs; dates follow the original order) ----------------
    rated_pairs = set(zip(ratings["user_id"], ratings["book_id"]))
    tr = to_read.reset_index()
    tr = tr[tr["user_id"].isin(chosen_set) & tr["book_id"].isin(book_ids)]
    tr = tr.drop_duplicates(["user_id", "book_id"])
    before = len(tr)
    tr = tr[[(u, b) not in rated_pairs for u, b in zip(tr["user_id"], tr["book_id"])]]
    log(f"  to-read rows already rated by the same member (dropped): {before - len(tr):,}")
    span = (today - ACTIVITY_START).days
    n_total = len(to_read)
    wtr = [(int(u), int(b), ACTIVITY_START + timedelta(days=int(i * span / n_total)))
           for i, u, b in zip(tr["index"], tr["user_id"], tr["book_id"])]
    insert_many(conn, "Wants_To_Read", ["member_id", "book_id", "added_date"], wtr)

    # ---------------- Cover pictures already downloaded by fetch_covers.py ----------------
    n_covers = load_cached(conn)
    log(f"Stored {n_covers:,} cover pictures from data/covers." if n_covers else
        "No cover pictures downloaded yet: run python app/fetch_covers.py to add them.")

    # ---------------- Business-rule triggers ----------------
    log("Creating triggers (sql/02_triggers.sql) ...")
    run_sql_file(conn, SQL / "02_triggers.sql")

    cur = conn.cursor()
    log("Final row counts:")
    for t in ["Book", "Author", "Writes", "Publisher", "Genre", "Classified_As", "Branch", "Branch_Hours",
              "Staff", "Librarian", "Admin", "Membership_Type", "Member", "Copy", "Loan", "Fine", "`Hold`",
              "Hold_Assignment", "Review", "Finds_Helpful", "Wants_To_Read", "Book_Cover"]:
        cur.execute(f"SELECT COUNT(*) FROM {t}")
        log(f"  {t.strip('`'):<16} {cur.fetchone()[0]:>10,}")
    cur.close()
    conn.close()
    log(f"Done in {time.time() - t_start:.0f}s.")


if __name__ == "__main__":
    main()
