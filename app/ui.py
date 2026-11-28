"""
Shared building blocks for the ShelfShare GUI pages: database helpers (a fresh connection for
every action, nothing is cached), friendly error messages, input widgets, the query panel,
book covers and who is signed in.
"""
import base64
import html
import re
import time
from contextlib import closing
from datetime import date, datetime

import mysql.connector
import pandas as pd
import streamlit as st

from db import connect
from queries import QUERIES, build_sql

QUERY_BY_ID = {q["id"]: q for q in QUERIES}
HOBBIT_SQL = "SELECT book_id FROM Book WHERE title LIKE 'The Hobbit%' ORDER BY book_id LIMIT 1"
PAGES = {}            # filled by gui.py on every run: page name -> st.Page, for st.switch_page


# ---------------------------------------------------------------------------
# Database helpers
# ---------------------------------------------------------------------------
def _py(params):
    """mysql-connector only takes plain Python values; numbers read with pandas are numpy types."""
    if params is None:
        return ()
    conv = lambda v: v.item() if hasattr(v, "item") and not isinstance(v, (str, bytes)) else v
    if isinstance(params, dict):
        return {k: conv(v) for k, v in params.items()}
    return tuple(conv(v) for v in params)


def fetch(sql, params=None):
    with closing(connect()) as conn, closing(conn.cursor()) as cur:
        cur.execute(sql, _py(params))
        cols = [d[0] for d in cur.description]
        return pd.DataFrame(cur.fetchall(), columns=cols)


def fetch_value(sql, params=None):
    df = fetch(sql, params)
    return None if df.empty else df.iat[0, 0]


def fetch_row(sql, params=None):
    df = fetch(sql, params)
    return None if df.empty else df.iloc[0]


def execute(sql, params):
    """Runs one INSERT and returns the new AUTO_INCREMENT id."""
    with closing(connect()) as conn, closing(conn.cursor()) as cur:
        cur.execute(sql, _py(params))
        conn.commit()
        return cur.lastrowid


def execute_update(sql, params):
    """Runs one UPDATE or DELETE and returns the number of rows it changed."""
    with closing(connect()) as conn, closing(conn.cursor()) as cur:
        cur.execute(sql, _py(params))
        conn.commit()
        return cur.rowcount


def transaction(steps):
    """Runs several statements as one transaction: all of them are committed, or none.
    `steps` is a list of (sql, params); returns (row count, new AUTO_INCREMENT id) of each statement."""
    with closing(connect()) as conn, closing(conn.cursor()) as cur:
        try:
            conn.start_transaction()
            results = []
            for sql, params in steps:
                cur.execute(sql, _py(params))
                results.append((cur.rowcount, cur.lastrowid))
            conn.commit()
            return results
        except Exception:
            conn.rollback()
            raise


def with_transaction(work):
    """Calls work(cursor) inside one transaction, for changes where a later statement needs the
    result of an earlier one. Commits if work returns normally, rolls back if it raises."""
    with closing(connect()) as conn, closing(conn.cursor()) as cur:
        try:
            conn.start_transaction()
            result = work(cur)
            conn.commit()
            return result
        except Exception:
            conn.rollback()
            raise


# ---------------------------------------------------------------------------
# Holds: setting copies aside (used by circulation, the collection page and members' holds)
# ---------------------------------------------------------------------------
# Copies on the shelf: active, not on an open loan, not set aside for a ready hold
ON_SHELF = """c.condition_status = 'active'
              AND NOT EXISTS (SELECT 1 FROM Loan l WHERE l.copy_id = c.copy_id AND l.return_date IS NULL)
              AND NOT EXISTS (SELECT 1 FROM Hold_Assignment ha JOIN `Hold` h ON h.hold_id = ha.hold_id
                               WHERE ha.copy_id = c.copy_id AND h.status = 'ready')"""


def set_aside(cur, hold_id, copy_id):
    """Makes a waiting hold ready and sets the copy aside for it. Call inside a transaction."""
    cur.execute("UPDATE `Hold` SET status = 'ready' WHERE hold_id = %s AND status = 'waiting'", (hold_id,))
    cur.execute("INSERT INTO Hold_Assignment (hold_id, copy_id) VALUES (%s, %s)", (hold_id, copy_id))


def fill_waiting_holds(cur, book_id, branch_id):
    """Gives the copies of a book that are on the shelf at a branch to the members who have waited
    longest for it there. Returns the names of the members whose hold became ready."""
    names = []
    while True:
        cur.execute("""SELECT h.hold_id, CONCAT(m.first_name, ' ', m.last_name)
                       FROM `Hold` h JOIN Member m ON m.member_id = h.member_id
                       WHERE h.book_id = %s AND h.pickup_branch_id = %s AND h.status = 'waiting'
                       ORDER BY h.placed_at, h.hold_id LIMIT 1""", (book_id, branch_id))
        hold = cur.fetchone()
        if hold is None:
            break
        cur.execute(f"""SELECT c.copy_id FROM Copy c WHERE c.book_id = %s AND c.branch_id = %s AND {ON_SHELF}
                        ORDER BY c.copy_id LIMIT 1""", (book_id, branch_id))
        copy = cur.fetchone()
        if copy is None:
            break
        set_aside(cur, hold[0], copy[0])
        names.append(hold[1])
    return names


def try_and_roll_back(sql, params):
    """Runs one statement inside a transaction that is always rolled back (used by the showcase
    page to show which rules the database enforces, without changing any data).
    Returns None if the database accepted the statement, or the error it raised."""
    with closing(connect()) as conn, closing(conn.cursor()) as cur:
        conn.start_transaction()
        try:
            cur.execute(sql, _py(params))
            return None
        except mysql.connector.Error as err:
            return err
        finally:
            conn.rollback()


def friendly_error(err):
    msg = str(getattr(err, "msg", err))
    if getattr(err, "errno", None) == 1062:
        if "email" in msg:
            return "That email address is already registered."
        if "uq_review_member_book" in msg:
            return "This member has already reviewed this book (one review per member per book)."
        if "finds_helpful" in msg.lower():
            return "You have already marked this review as helpful (once per review)."
        if "wants_to_read" in msg.lower():
            return "This book is already on the want-to-read list."
        return "This record already exists."
    if getattr(err, "errno", None) == 1452:
        return "A referenced record does not exist (check the IDs you entered)."
    if getattr(err, "sqlstate", None) == "45000":       # raised by our business-rule triggers
        return f"Not allowed: {msg}"
    if getattr(err, "errno", None) == 3819:
        return f"A value breaks a table constraint: {msg}"
    return f"Database error: {msg}"


def show_table(df, empty_message="Nothing to show.", height=None, column_config=None):
    if df.empty:
        st.info(empty_message, icon=":material/info:")
    else:
        st.dataframe(df, width="stretch", hide_index=True, column_config=column_config,
                     height=height or min(38 + 35 * len(df), 460))


def now():
    return datetime.now().strftime("%H:%M:%S")


def flash(where, kind, message):
    """Keeps a message for the next run, so it can be shown after st.rerun() has redrawn the
    page with the data as it is after the change."""
    st.session_state[f"flash_{where}"] = (kind, message)


def show_flash(where):
    kind, message = st.session_state.pop(f"flash_{where}", (None, None))
    if kind == "success":
        st.success(message, icon=":material/check_circle:")
    elif kind == "error":
        st.error(message, icon=":material/block:")
    elif kind == "info":
        st.info(message, icon=":material/info:")


def stars(rating):
    rating = int(rating)
    return "★" * rating + "☆" * (5 - rating)


# ---------------------------------------------------------------------------
# Who is signed in. st.session_state keeps only the account (who the user is),
# never query results.
# ---------------------------------------------------------------------------
def account():
    return st.session_state.get("account")


def sign_in(acct):
    st.session_state["account"] = acct


def sign_out():
    st.session_state.pop("account", None)
    st.session_state.pop("book_id", None)


# ---------------------------------------------------------------------------
# Books
# ---------------------------------------------------------------------------
SERIES_RE = re.compile(r"^(.*?)\s*\(([^()]*#[^()]*)\)$")     # "Title (Series, #2)" -> title, series

# Muted book-cloth colours for the drawn covers of books that have no cover picture
CLOTH = ["#0F5C4D", "#7A2E2A", "#2F4A6B", "#7C5F28", "#4B5A3A", "#5B4A6B", "#3E4C52"]
CARD_WIDTH = 150      # px; cards keep this width and wrap, so wider screens simply show more per row
COVER_WIDTH = 240     # px; the cover on a book's own page


def reading_width():
    """On wide monitors (for example 2560 px at 16:9), keeps this page at most 1680 px wide and
    centred, so lines of text and rows of covers stay a comfortable size. Data-heavy pages (staff
    pages, the feature showcase) do not call it and use up to 1840 px (set in gui.py) for their tables."""
    st.html("<style>.stMainBlockContainer { max-width: 1680px; margin: 0 auto; }</style>")


def cover_images(book_ids):
    """The cover pictures stored in Book_Cover for these books, as data: URLs keyed by book_id.
    Books without a stored cover are not in the result. Read fresh on every run, like all data."""
    ids = sorted({int(i) for i in book_ids})
    if not ids:
        return {}
    marks = ", ".join(["%s"] * len(ids))
    try:
        df = fetch(f"SELECT book_id, mime_type, image FROM Book_Cover WHERE book_id IN ({marks})", ids)
    except mysql.connector.Error as err:
        if err.errno == 1146:      # Book_Cover not created yet: fall back to cover_url
            return {}
        raise
    return {int(r.book_id): f"data:{r.mime_type};base64,{base64.b64encode(bytes(r.image)).decode()}"
            for r in df.itertuples()}


def cover_html(book_id, title, authors=None, picture=None, url=None, width=CARD_WIDTH):
    """A book cover in a 2:3 frame of `width` px. The picture is the cover stored in the database
    (`picture`, a data: URL); without one, the original cover_url from goodbooks-10k is used when it
    is not the 'nophoto' placeholder. Under the picture lies a drawn cloth cover with the title and
    author, which shows for books with no cover at all and whenever a picture cannot be loaded."""
    cloth = CLOTH[int(book_id) % len(CLOTH)]
    fs = max(11, round(width / 11))
    m = SERIES_RE.match(title)
    main = m.group(1) if m else title
    by = (authors or "").split(",")[0]
    rule = "border-top:1px solid rgba(244,237,221,.5);width:40%;margin:0 auto"
    drawn = (f"<div style='position:absolute;inset:0;display:flex;flex-direction:column;justify-content:center;"
             f"gap:{fs // 1.5:.0f}px;padding:{fs}px;text-align:center;color:#F4EDDD;"
             f"background:linear-gradient(90deg,rgba(0,0,0,.18) 0,rgba(0,0,0,0) 7%),{cloth}'>"
             f"<div style='{rule}'></div>"
             f"<div style='font-family:\"Source Serif Pro\",\"Source Serif 4\",Georgia,serif;font-weight:600;"
             f"font-size:{fs + 2}px;line-height:1.25;display:-webkit-box;-webkit-box-orient:vertical;"
             f"-webkit-line-clamp:5;overflow:hidden'>{html.escape(main)}</div>"
             + (f"<div style='font-size:{fs - 1}px;opacity:.85;line-height:1.3'>{html.escape(by)}</div>" if by else "")
             + f"<div style='{rule}'></div></div>")
    src = picture or (url if url and "nophoto" not in url else None)
    pic = ""
    if src:
        # A background picture, not an <img>: if it cannot be loaded, the drawn cover stays visible.
        pic = (f"<div style='position:absolute;inset:0;background:url(\"{html.escape(src)}\") center/cover "
               f"no-repeat'></div>")
    return (f"<div role='img' aria-label='Cover of {html.escape(title)}' style='position:relative;width:{width}px;"
            f"max-width:100%;aspect-ratio:2/3;border-radius:4px;box-shadow:0 1px 3px rgba(60,50,30,.25);"
            f"overflow:hidden'>{drawn}{pic}</div>")


def open_book(book_id):
    st.session_state["book_id"] = int(book_id)
    st.switch_page(PAGES["browse"])


def book_cards(df, key, width=CARD_WIDTH):
    """Shows books as covers of a fixed width that wrap onto new rows, so the number per row
    follows the screen width. Under each cover: the title, author and rating, and a link-style
    button to the book's page. If df has 'badge' and 'detail' columns (for example 'Overdue by
    6 days', 'Due Nov 21 at Clearing'), those are shown instead of the author and rating.
    df needs book_id, title, cover_url, and authors, avg_rating, reviews or badge, detail."""
    clamp = "display:-webkit-box;-webkit-box-orient:vertical;overflow:hidden;"
    has_status = "badge" in df.columns
    pictures = cover_images(df["book_id"])
    with st.container(horizontal=True, gap="medium"):
        for r in df.itertuples():
            with st.container(width=width, gap="small"):
                m = SERIES_RE.match(r.title)
                main = m.group(1) if m else r.title            # the series is on the book's page
                authors = getattr(r, "authors", None)
                lines = (cover_html(r.book_id, r.title, authors, pictures.get(int(r.book_id)), r.cover_url, width)
                         + f"<div title='{html.escape(r.title)}' style='{clamp}-webkit-line-clamp:2;margin-top:10px;"
                           f"font-weight:600;line-height:1.3;min-height:2.6em'>{html.escape(main)}</div>")
                if not has_status:
                    rating = ("No ratings yet" if r.avg_rating is None
                              else f"★ {float(r.avg_rating):.2f} · {int(r.reviews):,} reviews")
                    lines += (f"<div style='{clamp}-webkit-line-clamp:1;color:#5F584E;font-size:14px'>"
                              f"{html.escape(authors or '')}</div>"
                              f"<div style='color:#5F584E;font-size:14px'>{rating}</div>")
                st.markdown(lines, unsafe_allow_html=True)
                if has_status:
                    st.markdown(f"{r.badge}  \n<span style='color:#5F584E;font-size:14px'>{html.escape(r.detail)}</span>",
                                unsafe_allow_html=True)
                if st.button("View book", key=f"{key}_{r.Index}_{r.book_id}", type="tertiary",
                             icon=":material/arrow_forward:", icon_position="right"):
                    open_book(r.book_id)


def date_columns(*names, fmt="MMM D, YYYY"):
    """column_config that shows the given date columns as 'Nov 26, 2026'."""
    return {n: st.column_config.DateColumn(n, format=fmt) for n in names}


# Authors, average rating and number of visible reviews, as correlated subqueries on b.book_id
AUTHORS_OF = """(SELECT GROUP_CONCAT(a.name ORDER BY w.author_order SEPARATOR ', ')
                  FROM Writes w JOIN Author a ON a.author_id = w.author_id WHERE w.book_id = b.book_id)"""
RATING_OF = """(SELECT ROUND(AVG(r.rating), 2) FROM Review r
                 WHERE r.book_id = b.book_id AND r.hidden_by IS NULL)"""
REVIEWS_OF = """(SELECT COUNT(*) FROM Review r WHERE r.book_id = b.book_id AND r.hidden_by IS NULL)"""


# ---------------------------------------------------------------------------
# Input widgets
# ---------------------------------------------------------------------------
def book_picker(label, key, default_id=None):
    books = fetch("SELECT book_id, title, pub_year FROM Book ORDER BY title, pub_year")
    labels = [f"{t} ({y})" for t, y in zip(books["title"], books["pub_year"])]
    ids = books["book_id"].tolist()
    idx = ids.index(default_id) if default_id in ids else 0
    choice = st.selectbox(label + " — type to search", range(len(ids)), index=idx,
                          format_func=lambda i: labels[i], key=key)
    return int(ids[choice])


def branch_picker(label, key, default_id=None, optional=False, sql=None):
    branches = fetch(sql or "SELECT branch_id, name FROM Branch ORDER BY name")
    ids = branches["branch_id"].tolist()
    labels = branches["name"].tolist()
    if optional:
        ids, labels = [None] + ids, ["All branches"] + labels
    idx = ids.index(default_id) if default_id in ids else 0
    choice = st.selectbox(label, range(len(ids)), index=idx, format_func=lambda i: labels[i], key=key)
    return None if ids[choice] is None else int(ids[choice])


def member_input(label, key, default_id=None):
    mid = st.number_input(label, min_value=1, step=1, value=int(default_id or 1), key=key)
    info = fetch("""SELECT CONCAT(m.first_name, ' ', m.last_name) AS name, t.type_name, b.name AS branch
                    FROM Member m JOIN Membership_Type t ON t.type_id = m.type_id
                    JOIN Branch b ON b.branch_id = m.home_branch_id WHERE m.member_id = %s""", (int(mid),))
    if info.empty:
        st.caption(":material/warning: No member has this ID.")
    else:
        st.caption(f"Member: **{info.iat[0, 0]}** · {info.iat[0, 1]} membership · home branch {info.iat[0, 2]}")
    return int(mid)


def month_picker(label, key):
    months = fetch("""SELECT DISTINCT DATE_FORMAT(checkout_date, '%Y-%m-01') AS m
                      FROM Loan ORDER BY m DESC""")["m"].tolist()
    idx = 1 if len(months) > 1 else 0          # default: the last complete month
    return st.selectbox(label, months, index=idx, key=key,
                        format_func=lambda m: date.fromisoformat(m).strftime("%B %Y"))


def render_inputs(q, prefix, fixed=None, defaults=None):
    """Draws an input widget for every parameter of query q, except the ones in `fixed`
    (those come from the signed-in user). `defaults` overrides a parameter's default value."""
    fixed, defaults = fixed or {}, defaults or {}
    shown = [p for p in q["params"] if p["name"] not in fixed]
    values = dict(fixed)
    cols = st.columns(min(len(shown), 3)) if shown else []
    for i, p in enumerate(shown):
        key = f"{prefix}_q{q['id']}_{p['name']}"
        if p["name"] in defaults:
            default = defaults[p["name"]]
        else:
            default = fetch_value(p["default_sql"]) if "default_sql" in p else p.get("default")
        with cols[i % len(cols)]:
            kind = p["kind"]
            if kind == "text":
                values[p["name"]] = st.text_input(p["label"], value=default, key=key).strip()
            elif kind == "int":
                values[p["name"]] = int(st.number_input(p["label"], min_value=p["min"], max_value=p["max"],
                                                        value=default, step=1, key=key))
            elif kind == "book":
                values[p["name"]] = book_picker(p["label"], key, default)
            elif kind == "branch":
                values[p["name"]] = branch_picker(p["label"], key, default, p.get("optional", False))
            elif kind == "member":
                values[p["name"]] = member_input(p["label"], key, default)
            elif kind == "month":
                values[p["name"]] = month_picker(p["label"], key)
            elif kind == "choice":
                opts = list(p["options"])
                values[p["name"]] = st.selectbox(p["label"], opts, index=opts.index(default), key=key)
    return values


# ---------------------------------------------------------------------------
# Query panel: a list of queries on the left, the chosen query on the right
# ---------------------------------------------------------------------------
def query_panel(ids, prefix, fixed=None, fixed_notes=None, defaults=None):
    """Lets the user pick one of the queries in `ids`, set its inputs and run it.
    `fixed` maps parameter names to values taken from the signed-in user; those inputs are
    not shown, and `fixed_notes` explains them instead."""
    fixed, fixed_notes = fixed or {}, fixed_notes or {}
    qs = [QUERY_BY_ID[i] for i in ids]
    left, right = st.columns([1.25, 2.4], gap="large")
    with left:
        st.subheader("Available queries", anchor=False)
        labels = [f"{q['id']}. {q['title']}" for q in qs]
        picked = st.radio("Choose a query to run", range(len(qs)), format_func=lambda i: labels[i],
                          label_visibility="collapsed", key=f"{prefix}_pick")
    q = qs[picked]
    names = {p["name"] for p in q["params"]}
    q_fixed = {k: v for k, v in fixed.items() if k in names}
    with right:
        st.subheader(f"Query {q['id']}: {q['title']}", anchor=False)
        st.write(q["description"])
        for k in q_fixed:
            if k in fixed_notes:
                st.caption(fixed_notes[k])
        values = render_inputs(q, prefix, q_fixed, defaults)
        run = st.button("Run query", type="primary", icon=":material/play_arrow:", key=f"{prefix}_run{q['id']}")
        result = None
        if run:
            sql, params = build_sql(q, values)
            try:
                t0 = time.time()
                result = fetch(sql, params)
                elapsed = time.time() - t0
            except mysql.connector.Error as err:
                st.error(friendly_error(err))
            else:
                if result.empty:
                    st.info(f"No results match these inputs (checked against the database at {now()}).")
                else:
                    st.success(f"{len(result):,} row(s) returned in {elapsed:.2f} s, "
                               f"fetched from the database at {now()}. The rows are shown below.")
        with st.expander("Show the SQL behind this query"):
            st.code(q["sql"].strip(), language="sql")
    if result is not None and not result.empty:
        # The result spans the whole page, so wide results fit on laptop screens too.
        result.index = range(1, len(result) + 1)
        st.dataframe(result, width="stretch", height=min(38 + 35 * len(result), 560))
