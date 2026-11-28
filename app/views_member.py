"""Member pages: Home, Browse books (with a page for each book) and My account.
A member only ever sees and changes their own records (rule R22): the member ID always comes
from the signed-in account, never from a form."""
import html

import mysql.connector
import streamlit as st

from auth import hash_password, verify_password
from ui import (AUTHORS_OF, COVER_WIDTH, ON_SHELF, RATING_OF, REVIEWS_OF, account, book_cards, branch_picker,
                cover_html, cover_images, date_columns, reading_width, set_aside,
                execute, execute_update, fetch, fetch_row, fetch_value, flash, friendly_error, show_flash,
                show_table, stars, with_transaction)

# A member's holds; a waiting hold also shows its place in the queue for that book and branch.
HOLDS_SQL = """SELECT h.hold_id, h.book_id, b.title, br.name AS pickup_branch, h.placed_at, h.status,
                      CASE WHEN h.status = 'waiting' THEN
                           (SELECT COUNT(*) FROM `Hold` q
                             WHERE q.book_id = h.book_id AND q.pickup_branch_id = h.pickup_branch_id
                               AND q.status = 'waiting'
                               AND (q.placed_at, q.hold_id) <= (h.placed_at, h.hold_id))
                      END AS queue_position
               FROM `Hold` h
               JOIN Book b    ON b.book_id = h.book_id
               JOIN Branch br ON br.branch_id = h.pickup_branch_id
               WHERE h.member_id = %s"""

LANGUAGES = {"eng": "English", "de": "German", "ger": "German", "fre": "French", "fr": "French",
             "es": "Spanish", "spa": "Spanish", "it": "Italian", "ita": "Italian", "ind": "Indonesian",
             "id": "Indonesian", "ara": "Arabic", "ro": "Romanian", "pl": "Polish", "pol": "Polish",
             "da": "Danish", "dan": "Danish", "sv": "Swedish", "por": "Portuguese", "nl": "Dutch",
             "per": "Persian", "jpn": "Japanese", "mt": "Maltese", "ms": "Malay", "cs": "Czech",
             "et": "Estonian", "rus": "Russian", "zh": "Chinese", "no": "Norwegian"}

# When an open loan is due, in words
DUE_STATUS = """CASE WHEN l.due_date < CURDATE()
                     THEN CONCAT('Overdue by ', DATEDIFF(CURDATE(), l.due_date),
                                 IF(DATEDIFF(CURDATE(), l.due_date) = 1, ' day', ' days'))
                     WHEN l.due_date = CURDATE() THEN 'Due today'
                     ELSE CONCAT('Due in ', DATEDIFF(l.due_date, CURDATE()),
                                 IF(DATEDIFF(l.due_date, CURDATE()) = 1, ' day', ' days')) END"""


def _status(mid):
    return fetch_row(f"""
        SELECT m.first_name, t.type_name, t.max_loans, br.name AS branch, m.home_branch_id,
               (SELECT COUNT(*) FROM Loan l WHERE l.member_id = m.member_id AND l.return_date IS NULL)
                   AS open_loans,
               (SELECT COUNT(*) FROM Loan l WHERE l.member_id = m.member_id AND l.return_date IS NULL
                   AND l.due_date < CURDATE()) AS overdue,
               (SELECT COUNT(*) FROM Loan l WHERE l.member_id = m.member_id AND l.return_date IS NULL
                   AND l.due_date BETWEEN CURDATE() AND DATE_ADD(CURDATE(), INTERVAL 7 DAY)) AS due_soon,
               (SELECT COUNT(*) FROM `Hold` h WHERE h.member_id = m.member_id AND h.status = 'ready')
                   AS holds_ready,
               (SELECT COUNT(*) FROM `Hold` h WHERE h.member_id = m.member_id AND h.status = 'waiting')
                   AS holds_waiting,
               (SELECT COALESCE(SUM(f.amount), 0) FROM Fine f JOIN Loan l ON l.loan_id = f.loan_id
                 WHERE l.member_id = m.member_id AND f.paid_date IS NULL) AS unpaid
        FROM Member m
        JOIN Membership_Type t ON t.type_id = m.type_id
        JOIN Branch br         ON br.branch_id = m.home_branch_id
        WHERE m.member_id = %s""", (mid,))


# Renewal rules: a loan can be renewed once, before it is due, and only if nobody is waiting for the
# book at the branch that owns the copy. Renewing adds the membership type's loan period again.
# ("Renewed once" = the loan is already longer than one loan period.)
RENEWABLE = """l.return_date IS NULL AND l.due_date >= CURDATE()
               AND DATEDIFF(l.due_date, l.checkout_date) <= t.loan_days
               AND NOT EXISTS (SELECT 1 FROM `Hold` h WHERE h.book_id = c.book_id
                                 AND h.pickup_branch_id = c.branch_id AND h.status = 'waiting')"""


def _open_loans(mid):
    return fetch(f"""SELECT l.loan_id, b.title, br.name AS branch, l.checkout_date, l.due_date,
                            {DUE_STATUS} AS status, l.due_date < CURDATE() AS overdue,
                            DATEDIFF(l.due_date, l.checkout_date) > t.loan_days AS renewed,
                            EXISTS (SELECT 1 FROM `Hold` h WHERE h.book_id = c.book_id
                                      AND h.pickup_branch_id = c.branch_id AND h.status = 'waiting') AS wanted,
                            DATE_ADD(l.due_date, INTERVAL t.loan_days DAY) AS new_due, t.loan_days
                     FROM Loan l
                     JOIN Copy c    ON c.copy_id = l.copy_id
                     JOIN Book b    ON b.book_id = c.book_id
                     JOIN Branch br ON br.branch_id = c.branch_id
                     JOIN Member m  ON m.member_id = l.member_id
                     JOIN Membership_Type t ON t.type_id = m.type_id
                     WHERE l.member_id = %s AND l.return_date IS NULL
                     ORDER BY l.due_date""", (mid,))


def _renew(mid, loan_id):
    """Renews one of the member's own loans. The rules are part of the UPDATE, so a loan that may
    not be renewed is simply not changed (0 rows)."""
    return execute_update(f"""UPDATE Loan l
                              JOIN Copy c ON c.copy_id = l.copy_id
                              JOIN Member m ON m.member_id = l.member_id
                              JOIN Membership_Type t ON t.type_id = m.type_id
                              SET l.due_date = DATE_ADD(l.due_date, INTERVAL t.loan_days DAY)
                              WHERE l.loan_id = %s AND l.member_id = %s AND {RENEWABLE}""", (loan_id, mid))


def _loans_now(mid):
    show_flash("loans")
    loans = _open_loans(mid)
    if loans.empty:
        st.info("You have no books on loan.", icon=":material/info:")
        return
    st.caption(f"You can renew a book once, before it is due, if nobody is waiting for it. Renewing adds "
               f"another {int(loans.loan_days.iat[0])} days.")
    for r in loans.itertuples():
        with st.container(border=True):
            row = st.container(horizontal=True, vertical_alignment="center", horizontal_alignment="distribute")
            badge = f":red-badge[{r.status}]" if r.overdue else f":gray-badge[{r.status}]"
            row.markdown(f"**{html.escape(r.title)}** &nbsp;{badge}  \nFrom {r.branch} · checked out "
                         f"{r.checkout_date:%b %d, %Y} · due {r.due_date:%b %d, %Y}"
                         + (" · renewed" if r.renewed else ""), unsafe_allow_html=True)
            if r.overdue:
                row.caption("Overdue, so it cannot be renewed. Please bring it back.")
            elif r.renewed:
                row.caption("Already renewed once.")
            elif r.wanted:
                row.caption("Another member is waiting for this book, so it cannot be renewed.")
            elif row.button(f"Renew until {r.new_due:%b %d}", key=f"renew_{r.loan_id}", icon=":material/autorenew:"):
                if _renew(mid, int(r.loan_id)):
                    flash("loans", "success", f"{r.title} is renewed. It is now due {r.new_due:%B %d, %Y}.")
                else:
                    flash("loans", "error", "This loan can no longer be renewed.")
                st.rerun()


# ---------------------------------------------------------------------------
# Home
# ---------------------------------------------------------------------------
# Same idea as query 7 (books in the genres the member rates 4 or 5 stars, not yet reviewed or
# borrowed), limited to the 300 closest genre matches so that the home page opens quickly.
RECOMMEND_SQL = f"""
WITH liked_genres AS (
    SELECT DISTINCT ca.genre_id
    FROM Review r JOIN Classified_As ca ON ca.book_id = r.book_id
    WHERE r.member_id = %(me)s AND r.hidden_by IS NULL AND r.rating >= 4
),
candidates AS (
    SELECT ca.book_id, COUNT(*) AS matching_genres
    FROM Classified_As ca JOIN liked_genres lg ON lg.genre_id = ca.genre_id
    WHERE NOT EXISTS (SELECT 1 FROM Review r WHERE r.member_id = %(me)s AND r.book_id = ca.book_id)
      AND NOT EXISTS (SELECT 1 FROM Loan l JOIN Copy c ON c.copy_id = l.copy_id
                       WHERE l.member_id = %(me)s AND c.book_id = ca.book_id)
    GROUP BY ca.book_id
    ORDER BY matching_genres DESC
    LIMIT 300
)
SELECT b.book_id, b.title, b.cover_url, {AUTHORS_OF} AS authors,
       cd.matching_genres, {RATING_OF} AS avg_rating, {REVIEWS_OF} AS reviews
FROM candidates cd JOIN Book b ON b.book_id = cd.book_id
HAVING reviews >= 20
ORDER BY matching_genres DESC, avg_rating DESC
LIMIT %(limit)s"""

POPULAR_SQL = f"""SELECT b.book_id, b.title, b.cover_url, {AUTHORS_OF} AS authors,
                         {RATING_OF} AS avg_rating, {REVIEWS_OF} AS reviews
                  FROM Book b
                  WHERE b.book_id IN (SELECT book_id FROM (
                          SELECT c.book_id FROM Loan l JOIN Copy c ON c.copy_id = l.copy_id
                          WHERE l.checkout_date >= DATE_SUB(CURDATE(), INTERVAL 3 MONTH)
                          GROUP BY c.book_id ORDER BY COUNT(*) DESC LIMIT %(limit)s) x)
                  ORDER BY reviews DESC"""


# The member's own books: open loans and active holds
MY_BOOKS_SQL = """
SELECT b.book_id, b.title, b.cover_url, 'loan' AS kind, l.due_date,
       DATEDIFF(l.due_date, CURDATE()) AS days_left, br.name AS branch,
       NULL AS hold_status, NULL AS queue_position
FROM Loan l
JOIN Copy c    ON c.copy_id = l.copy_id
JOIN Book b    ON b.book_id = c.book_id
JOIN Branch br ON br.branch_id = c.branch_id
WHERE l.member_id = %(me)s AND l.return_date IS NULL
UNION ALL
SELECT b.book_id, b.title, b.cover_url, 'hold', NULL, NULL, br.name, h.status,
       CASE WHEN h.status = 'waiting' THEN
            (SELECT COUNT(*) FROM `Hold` q
              WHERE q.book_id = h.book_id AND q.pickup_branch_id = h.pickup_branch_id AND q.status = 'waiting'
                AND (q.placed_at, q.hold_id) <= (h.placed_at, h.hold_id)) END
FROM `Hold` h
JOIN Book b    ON b.book_id = h.book_id
JOIN Branch br ON br.branch_id = h.pickup_branch_id
WHERE h.member_id = %(me)s AND h.status IN ('ready', 'waiting')"""


def _days(n):
    return f"{n} day{'s' if n != 1 else ''}"


def _my_books(mid):
    """Loans and holds with a status badge, the most urgent first."""
    books = fetch(MY_BOOKS_SQL, {"me": mid})
    badges, details, order = [], [], []
    for r in books.itertuples():
        if r.kind == "loan":
            left = int(r.days_left)
            if left < 0:
                badges.append(f":red-badge[:material/schedule: Overdue by {_days(-left)}]")
                order.append((0, left))
            elif left == 0:
                badges.append(":orange-badge[:material/schedule: Due today]")
                order.append((1, left))
            elif left <= 7:
                badges.append(f":yellow-badge[Due in {_days(left)}]")
                order.append((2, left))
            else:
                badges.append(f":gray-badge[Due in {_days(left)}]")
                order.append((4, left))
            details.append(f"Due {r.due_date:%b %d, %Y} · {r.branch}")
        elif r.hold_status == "ready":
            badges.append(":green-badge[:material/inventory_2: Ready for pickup]")
            details.append(f"Waiting for you at {r.branch}")
            order.append((1, 0))
        else:
            badges.append(f":gray-badge[On hold · number {int(r.queue_position)} in line]")
            details.append(f"Pickup at {r.branch}")
            order.append((5, int(r.queue_position)))
    books["badge"], books["detail"], books["order"] = badges, details, order
    return books.sort_values("order") if not books.empty else books


def member_home():
    reading_width()
    acct = account()
    mid = acct["member_id"]
    s = _status(mid)
    st.title(f"Welcome back, {s.first_name}", anchor=False)
    fines = f" · unpaid fines ${s.unpaid:,.2f}" if s.unpaid else ""
    st.caption(f"{s.type_name} membership · home branch {s.branch} · {s.open_loans} of {s.max_loans} books "
               f"on loan{fines}")
    show_flash("home")

    st.subheader("Your books", anchor=False)
    mine = _my_books(mid)
    if mine.empty:
        st.info("Nothing on loan or on hold. Find your next book under Browse books.", icon=":material/info:")
    else:
        book_cards(mine, "mine", width=180)    # wider: they carry a status line

    st.subheader("Recommended for you", anchor=False,
                 help="Books in the genres you rate 4 or 5 stars that you have not read or borrowed yet, "
                      "best rated first (the logic of query 7).")
    recs = fetch(RECOMMEND_SQL, {"me": mid, "limit": 6})
    if recs.empty:
        st.caption("Rate a few books 4 or 5 stars to get recommendations. Until then, these are the most "
                   "borrowed books of the last three months.")
        recs = fetch(POPULAR_SQL, {"limit": 6})
    book_cards(recs, "rec")


# ---------------------------------------------------------------------------
# Browse books
# ---------------------------------------------------------------------------
SORTS = {
    "Most reviewed": ("reviews DESC", ""),
    "Highest rated": ("avg_rating DESC, reviews DESC", "HAVING reviews >= 50"),
    "Newest": ("b.pub_year DESC, reviews DESC", ""),
}


def browse():
    reading_width()
    acct = account()
    if st.session_state.get("book_id"):
        book_page(int(st.session_state["book_id"]), acct["member_id"])
        return
    st.title("Browse books", anchor=False)
    genres = fetch("SELECT genre_id, name FROM Genre ORDER BY name")
    g_ids = [None] + genres["genre_id"].tolist()
    g_labels = ["All genres"] + genres["name"].str.capitalize().tolist()
    c1, c2, c3 = st.columns([3, 1.4, 1.4])
    text = c1.text_input("Search by title or author", key="br_text",
                         placeholder="For example: Le Guin, or The Name of the Wind").strip()
    g = c2.selectbox("Genre", range(len(g_ids)), format_func=lambda i: g_labels[i], key="br_genre")
    sort = c3.selectbox("Sort by", list(SORTS), key="br_sort")
    order, having = SORTS[sort]
    books = fetch(f"""
        SELECT b.book_id, b.title, b.cover_url, {AUTHORS_OF} AS authors,
               {RATING_OF} AS avg_rating, {REVIEWS_OF} AS reviews
        FROM Book b
        WHERE (%(text)s = '' OR b.title LIKE %(like)s
               OR EXISTS (SELECT 1 FROM Writes w JOIN Author a ON a.author_id = w.author_id
                           WHERE w.book_id = b.book_id AND a.name LIKE %(like)s))
          AND (%(genre)s IS NULL OR EXISTS (SELECT 1 FROM Classified_As ca
                                             WHERE ca.book_id = b.book_id AND ca.genre_id = %(genre)s))
        {having}
        ORDER BY {order}, b.book_id
        LIMIT 24""", {"text": text, "like": f"%{text}%", "genre": None if g_ids[g] is None else int(g_ids[g])})
    if books.empty:
        st.info("No book matches this search. Try part of the title or the author's last name.")
        return
    note = " Only books with at least 50 reviews are ranked by rating." if having else ""
    st.caption(f"{'The first 24 matches' if len(books) == 24 else f'{len(books)} matches'}, "
               f"{sort.lower()} first.{note}")
    book_cards(books, "br")


def book_page(book_id, mid):
    if st.button("All books", icon=":material/arrow_back:", type="tertiary"):
        st.session_state.pop("book_id", None)
        st.rerun()
    b = fetch_row(f"""SELECT b.book_id, b.title, b.pub_year, b.language, b.isbn13, b.cover_url,
                             p.name AS publisher, {AUTHORS_OF} AS authors,
                             {RATING_OF} AS avg_rating, {REVIEWS_OF} AS reviews
                      FROM Book b JOIN Publisher p ON p.publisher_id = b.publisher_id
                      WHERE b.book_id = %s""", (book_id,))
    genres = fetch("""SELECT g.name FROM Classified_As ca JOIN Genre g ON g.genre_id = ca.genre_id
                      WHERE ca.book_id = %s ORDER BY g.name""", (book_id,))["name"].tolist()
    show_flash("book")

    # Cover and action panel keep a fixed width; the middle column takes what the screen has left.
    row = st.container(horizontal=True, gap="large", wrap=False)
    c_cover = row.container(width=COVER_WIDTH)
    c_info = row.container(width="stretch")
    c_act = row.container(width=330)
    with c_cover:
        st.markdown(cover_html(b.book_id, b.title, b.authors, cover_images([b.book_id]).get(int(b.book_id)),
                               b.cover_url, COVER_WIDTH), unsafe_allow_html=True)
    with c_info:
        st.title(b.title, anchor=False)
        st.markdown(f"by **{html.escape(b.authors or 'Unknown author')}**")
        if b.avg_rating is not None:
            st.markdown(f"<span style='color:#A86B12;font-size:20px'>{stars(round(float(b.avg_rating)))}</span>"
                        f"&nbsp; **{float(b.avg_rating):.2f}** from {int(b.reviews):,} ratings",
                        unsafe_allow_html=True)
        if genres:
            st.markdown(" ".join(f":green-badge[{g.capitalize()}]" for g in genres))
        year = f"{-b.pub_year} BCE" if b.pub_year < 0 else str(b.pub_year)
        st.caption(f"First published {year} · {b.publisher} · {LANGUAGES.get(b.language, b.language)} · "
                   f"ISBN {b.isbn13}")
        st.markdown("**On the shelf now**", help="Active copies that are not on loan and not set aside for a "
                                                  "hold (the check of query 2).")
        shelf = fetch(f"""SELECT br.name AS Branch, CONCAT(br.street, ', ', br.city) AS Address,
                                 COUNT(*) AS Copies
                          FROM Copy c JOIN Branch br ON br.branch_id = c.branch_id
                          WHERE c.book_id = %s AND {ON_SHELF}
                          GROUP BY br.branch_id, br.name, br.street, br.city
                          ORDER BY Copies DESC, Branch""", (book_id,))
        if shelf.empty:
            st.markdown("Every copy is out right now. With a hold, the next copy that comes back to your "
                        "pickup branch is set aside for you.")
        else:
            show_table(shelf, height=min(38 + 35 * len(shelf), 220))
        _reviews(book_id, mid)
    with c_act:
        with st.container(border=True):
            _borrow_panel(b, mid)
        with st.container(border=True):
            _my_review(book_id, mid)


def _borrow_panel(b, mid):
    home_id = int(fetch_value("SELECT home_branch_id FROM Member WHERE member_id = %s", (mid,)))
    active = fetch_row("""SELECT h.status, br.name FROM `Hold` h JOIN Branch br ON br.branch_id = h.pickup_branch_id
                          WHERE h.member_id = %s AND h.book_id = %s AND h.status IN ('waiting', 'ready')""",
                       (mid, int(b.book_id)))
    st.markdown("**Borrow this book**")
    if active is not None:
        st.write(f"You have a hold on this book at {active['name']} "
                 f"({'ready for pickup' if active.status == 'ready' else 'waiting'}).")
        st.caption("You can cancel it under My account.")
    else:
        branch_id = branch_picker("Pickup branch", "hold_branch", home_id)
        if st.button("Place hold", type="primary", icon=":material/bookmark_add:", width="stretch"):
            _place_hold(mid, int(b.book_id), branch_id)

    reviewed = fetch_value("SELECT COUNT(*) FROM Review WHERE member_id = %s AND book_id = %s", (mid, int(b.book_id)))
    on_list = fetch_value("SELECT COUNT(*) FROM Wants_To_Read WHERE member_id = %s AND book_id = %s",
                          (mid, int(b.book_id)))
    if reviewed:
        st.caption("You have rated this book, so it is not on your want-to-read list.")
    elif on_list:
        if st.button("On your want-to-read list · Remove", icon=":material/check:", width="stretch"):
            execute_update("DELETE FROM Wants_To_Read WHERE member_id = %s AND book_id = %s", (mid, int(b.book_id)))
            flash("book", "success", "Removed from your want-to-read list.")
            st.rerun()
    elif st.button("Add to want-to-read", icon=":material/playlist_add:", width="stretch"):
        try:
            execute("INSERT INTO Wants_To_Read (member_id, book_id) VALUES (%s, %s)", (mid, int(b.book_id)))
        except mysql.connector.Error as err:
            flash("book", "error", friendly_error(err))
        else:
            flash("book", "success", "Added to your want-to-read list.")
        st.rerun()


def _place_hold(mid, book_id, branch_id):
    """Places a hold. If nobody is ahead in the queue and a copy is on the shelf at the pickup
    branch, that copy is set aside right away (hold 'ready' + Hold_Assignment), all in one transaction."""
    def work(cur):
        cur.execute("INSERT INTO `Hold` (member_id, book_id, pickup_branch_id) VALUES (%s, %s, %s)",
                    (mid, book_id, branch_id))
        hold_id = cur.lastrowid
        cur.execute("""SELECT COUNT(*) FROM `Hold` h JOIN `Hold` me ON me.hold_id = %s
                       WHERE h.book_id = me.book_id AND h.pickup_branch_id = me.pickup_branch_id
                         AND h.status = 'waiting' AND (h.placed_at, h.hold_id) <= (me.placed_at, me.hold_id)""",
                    (hold_id,))
        position = cur.fetchone()[0]
        cur.execute(f"""SELECT c.copy_id FROM Copy c WHERE c.book_id = %s AND c.branch_id = %s AND {ON_SHELF}
                        ORDER BY c.copy_id LIMIT 1""", (book_id, branch_id))
        copy = cur.fetchone()
        if position == 1 and copy:
            set_aside(cur, hold_id, copy[0])
            return "ready", position
        return "waiting", position

    try:
        status, position = with_transaction(work)
    except mysql.connector.Error as err:
        flash("book", "error", friendly_error(err))
    else:
        branch = fetch_value("SELECT name FROM Branch WHERE branch_id = %s", (branch_id,))
        if status == "ready":
            flash("book", "success", f"Hold placed. A copy was on the shelf, so it is now set aside for you "
                                     f"at {branch}.")
        else:
            flash("book", "success", f"Hold placed at {branch}. You are number {position} in line.")
    st.rerun()


def _reviews(book_id, mid):
    with st.container():
        st.subheader("Reviews", anchor=False, help="Most helpful first (the logic of query 11).")
        show_flash("review")
        many = st.toggle("Show 20 reviews instead of 5", key=f"rv_more_{book_id}")
        revs = fetch("""SELECT r.review_id, CONCAT(m.first_name, ' ', m.last_name) AS reviewer, r.rating,
                               r.review_date, r.review_text, COUNT(f.member_id) AS helpful_votes,
                               r.member_id = %(me)s AS own,
                               COALESCE(MAX(f.member_id = %(me)s), 0) AS marked
                        FROM Review r
                        JOIN Member m             ON m.member_id = r.member_id
                        LEFT JOIN Finds_Helpful f ON f.review_id = r.review_id
                        WHERE r.book_id = %(book)s AND r.hidden_by IS NULL AND r.review_text IS NOT NULL
                        GROUP BY r.review_id, m.first_name, m.last_name, r.rating, r.review_date,
                                 r.review_text, r.member_id
                        ORDER BY helpful_votes DESC, r.review_date DESC
                        LIMIT %(limit)s""", {"me": mid, "book": book_id, "limit": 20 if many else 5})
        if revs.empty:
            st.info("No written reviews yet. Be the first to write one.", icon=":material/info:")
            return
        rule = "<hr style='margin:6px 0 14px;border:none;border-top:1px solid #E2DBCB'>"
        for r in revs.itertuples():
            st.markdown(rule + f"<b>{html.escape(r.reviewer)}</b> · <span style='color:#A86B12'>{stars(r.rating)}</span>"
                        f" · {r.review_date:%b %d, %Y}", unsafe_allow_html=True)
            text = r.review_text
            st.write(text if len(text) <= 600 else text[:600].rsplit(" ", 1)[0] + " …")
            if len(text) > 600:
                with st.expander("Read the whole review"):
                    st.write(text)
            votes = int(r.helpful_votes)
            row = st.container(horizontal=True, vertical_alignment="center", gap="medium")
            if r.own:
                row.caption("Your review")
            elif r.marked:
                row.button("You found this helpful", key=f"hp_{r.review_id}", disabled=True,
                           icon=":material/thumb_up:", type="tertiary")
            elif row.button("Helpful", key=f"hp_{r.review_id}", icon=":material/thumb_up:", type="tertiary"):
                try:
                    execute("INSERT INTO Finds_Helpful (member_id, review_id) VALUES (%s, %s)",
                            (mid, int(r.review_id)))
                except mysql.connector.Error as err:
                    flash("review", "error", friendly_error(err))
                else:
                    flash("review", "success", f"Thanks. You marked {r.reviewer}'s review as helpful.")
                st.rerun()
            row.caption(f"{votes:,} member{'s' if votes != 1 else ''} found this helpful")


def _my_review(book_id, mid):
    mine = fetch_row("""SELECT review_id, rating, review_text, review_date, hidden_by FROM Review
                        WHERE member_id = %s AND book_id = %s""", (mid, book_id))
    if mine is not None:
        st.markdown(f"**Your review** · <span style='color:#A86B12'>{stars(mine.rating)}</span> · "
                    f"{mine.review_date:%b %d, %Y}", unsafe_allow_html=True)
        st.write(mine.review_text or "You rated this book without writing a review.")
        if mine.hidden_by is not None:
            st.caption("An admin has hidden this review, so it does not count toward the average.")
        return
    st.markdown("**Rate and review this book**")
    with st.form("write_review", border=False):
        rating = st.feedback("stars", key="rv_rating")
        text = st.text_area("Your review (optional)", max_chars=2000, key="rv_text", height=140)
        posted = st.form_submit_button("Post review", type="primary", width="stretch")
    if posted:
        if rating is None:
            st.error("Choose a rating from 1 to 5 stars.")
        else:
            _post_review(mid, book_id, rating + 1, text.strip() or None)


def _post_review(mid, book_id, rating, text):
    """Adds the review and takes the book off the member's want-to-read list, in one transaction."""
    def work(cur):
        cur.execute("""INSERT INTO Review (member_id, book_id, rating, review_text, review_date)
                       VALUES (%s, %s, %s, %s, CURDATE())""", (mid, book_id, rating, text))
        cur.execute("DELETE FROM Wants_To_Read WHERE member_id = %s AND book_id = %s", (mid, book_id))
        return cur.rowcount

    try:
        removed = with_transaction(work)
    except mysql.connector.Error as err:
        st.error(friendly_error(err))
        return
    avg = fetch_value("SELECT ROUND(AVG(rating), 2) FROM Review WHERE book_id = %s AND hidden_by IS NULL", (book_id,))
    flash("book", "success", f"Review posted. The book's average rating is now {float(avg):.2f}."
          + (" It was taken off your want-to-read list." if removed else ""))
    st.rerun()


# ---------------------------------------------------------------------------
# My account
# ---------------------------------------------------------------------------
def my_account():
    reading_width()
    acct = account()
    mid = acct["member_id"]
    st.title("My account", anchor=False)
    st.caption(f"Signed in as {acct['name']}. Only your own records are shown here.")
    t_loans, t_holds, t_fines, t_reviews, t_list, t_profile = st.tabs(
        ["Loans", "Holds", "Fines", "My reviews", "Want to read", "Profile"], key="account_tab", on_change="rerun")

    with t_loans:
        st.subheader("On loan now")
        _loans_now(mid)
        st.subheader("Returned")
        show_table(fetch("""SELECT b.title AS Book, br.name AS Branch, l.checkout_date AS `Checked out`,
                                   l.due_date AS `Due date`, l.return_date AS Returned
                            FROM Loan l
                            JOIN Copy c    ON c.copy_id = l.copy_id
                            JOIN Book b    ON b.book_id = c.book_id
                            JOIN Branch br ON br.branch_id = c.branch_id
                            WHERE l.member_id = %s AND l.return_date IS NOT NULL
                            ORDER BY l.return_date DESC LIMIT 20""", (mid,)),
                   "You have not returned any books yet.",
                   column_config=date_columns("Checked out", "Due date", "Returned"))

    with t_holds:
        show_flash("holds")
        active = fetch(HOLDS_SQL + " AND h.status IN ('ready', 'waiting') ORDER BY h.status = 'ready' DESC, h.placed_at",
                       (mid,))
        st.subheader("Active holds")
        if active.empty:
            st.info("No active holds. Place one from a book's page.")
        for r in active.itertuples():
            with st.container(border=True):
                row = st.container(horizontal=True, vertical_alignment="center", horizontal_alignment="distribute")
                state = (":green-badge[:material/inventory_2: Ready for pickup]" if r.status == "ready"
                         else f":gray-badge[Waiting · number {int(r.queue_position)} in line]")
                row.markdown(f"**{html.escape(r.title)}** &nbsp;{state}  \nPickup at {r.pickup_branch} · "
                             f"placed {r.placed_at:%b %d, %Y}", unsafe_allow_html=True)
                if row.button("Cancel hold", key=f"cancel_{r.hold_id}"):
                    n = execute_update("""UPDATE `Hold` SET status = 'cancelled'
                                          WHERE hold_id = %s AND member_id = %s AND status IN ('waiting', 'ready')""",
                                       (int(r.hold_id), mid))
                    flash("holds", "success" if n else "error",
                          f"Your hold on {r.title} is cancelled." if n else "This hold is no longer active.")
                    st.rerun()
        st.subheader("Earlier holds")
        past = fetch(HOLDS_SQL + " AND h.status NOT IN ('ready', 'waiting') ORDER BY h.placed_at DESC LIMIT 20", (mid,))
        past["status"] = past["status"].str.replace("_", " ").str.capitalize() if not past.empty else past["status"]
        show_table(past.rename(columns={"title": "Book", "pickup_branch": "Pickup branch", "placed_at": "Placed",
                                        "status": "Outcome"})[["Book", "Pickup branch", "Placed", "Outcome"]],
                   "No earlier holds.", column_config=date_columns("Placed"))

    with t_fines:
        fines = fetch("""SELECT b.title AS Book, f.reason AS Reason, f.amount AS Amount,
                                f.issued_date AS Issued, f.paid_date AS Paid
                         FROM Fine f
                         JOIN Loan l ON l.loan_id = f.loan_id
                         JOIN Copy c ON c.copy_id = l.copy_id
                         JOIN Book b ON b.book_id = c.book_id
                         WHERE l.member_id = %s
                         ORDER BY f.paid_date IS NOT NULL DESC, f.issued_date DESC""", (mid,))
        unpaid = fines.loc[fines["Paid"].isna(), "Amount"].sum() if not fines.empty else 0
        c1, c2 = st.columns(2)
        c1.metric("Unpaid", f"${unpaid:,.2f}", border=True)
        c2.metric("Fines in total", len(fines), border=True)
        st.caption("Fines are paid at the desk of any branch.")
        show_table(fines, "You have never been fined.", column_config={
            **date_columns("Issued", "Paid"), "Amount": st.column_config.NumberColumn(format="$%.2f")})

    with t_reviews:
        show_table(fetch("""SELECT b.title AS Book, r.rating AS Rating, r.review_date AS Date,
                                   (SELECT COUNT(*) FROM Finds_Helpful f WHERE f.review_id = r.review_id)
                                       AS `Found helpful`,
                                   IF(r.hidden_by IS NULL, 'Visible', 'Hidden by an admin') AS Status,
                                   LEFT(r.review_text, 120) AS Review
                            FROM Review r JOIN Book b ON b.book_id = r.book_id
                            WHERE r.member_id = %s
                            ORDER BY r.review_date DESC, r.review_id DESC LIMIT 50""", (mid,)),
                   "You have not reviewed any books yet.", column_config=date_columns("Date"))

    with t_list:
        books = fetch(f"""SELECT b.book_id, b.title, b.cover_url, {AUTHORS_OF} AS authors,
                                 {RATING_OF} AS avg_rating, {REVIEWS_OF} AS reviews
                          FROM Wants_To_Read w JOIN Book b ON b.book_id = w.book_id
                          WHERE w.member_id = %s ORDER BY w.added_date DESC, b.title""", (mid,))
        if books.empty:
            st.info("Your want-to-read list is empty. Add books from their pages.")
        else:
            st.caption(f"{len(books)} book{'s' if len(books) != 1 else ''}, newest first.")
            book_cards(books, "wtr")

    with t_profile:
        _profile(mid)


def _profile(mid):
    p = fetch_row("""SELECT CONCAT(m.first_name, ' ', m.last_name) AS name, m.email, m.phone, m.join_date,
                            br.name AS branch, t.type_name, t.max_loans, t.loan_days, t.daily_fee
                     FROM Member m JOIN Branch br ON br.branch_id = m.home_branch_id
                     JOIN Membership_Type t ON t.type_id = m.type_id
                     WHERE m.member_id = %s""", (mid,))
    left, right = st.columns(2, gap="large")
    with left:
        st.subheader("Your details")
        st.markdown(f"**{p['name']}**  \n{p.email}  \n{p.phone}  \nHome branch: {p.branch}  \n"
                    f"Member since {p.join_date:%B %d, %Y}")
        st.markdown(f"**{p.type_name} membership**: up to {p.max_loans} books at once, {p.loan_days} days each, "
                    f"${p.daily_fee} a day late fee (at most $30 per loan).")
    with right:
        st.subheader("Change password")
        show_flash("password")
        with st.form("change_pw", clear_on_submit=True):
            old = st.text_input("Current password", type="password")
            new = st.text_input("New password (at least 6 characters)", type="password")
            new2 = st.text_input("Repeat the new password", type="password")
            ok = st.form_submit_button("Change password", type="primary")
        if ok:
            stored = fetch_value("SELECT password_hash FROM Member WHERE member_id = %s", (mid,))
            if not verify_password(old, stored):
                st.error("The current password is wrong.")
            elif len(new) < 6:
                st.error("The new password needs at least 6 characters.")
            elif new != new2:
                st.error("The two new passwords are different.")
            else:
                execute_update("UPDATE Member SET password_hash = %s WHERE member_id = %s", (hash_password(new), mid))
                flash("password", "success", "Your password is changed. Use it the next time you sign in.")
                st.rerun()
