"""Pages that need no account: Sign in / Create account, and the Feature showcase."""
import re

import mysql.connector
import streamlit as st

from auth import hash_password, verify_password
from queries import QUERIES
from ui import (branch_picker, execute, fetch, fetch_row, fetch_value, friendly_error, now, query_panel,
                reading_width, show_table, sign_in, try_and_roll_back)

LOGO_SVG = ("<svg width='56' height='56' viewBox='0 0 44 44' aria-hidden='true'>"
            "<rect x='7' y='8' width='7' height='28' rx='1.5' fill='#0F5C4D'/>"
            "<rect x='16' y='12' width='7' height='24' rx='1.5' fill='#168A6E'/>"
            "<rect x='26' y='9' width='6' height='27' rx='1.5' transform='rotate(-14 29 36)' fill='#A86B12'/>"
            "<rect x='4' y='36.5' width='36' height='2.5' rx='1' fill='#4A4237'/></svg>")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
TABLES = ["Book", "Book_Cover", "Author", "Writes", "Publisher", "Genre", "Classified_As", "Branch", "Branch_Hours",
          "Staff", "Librarian", "Admin", "Membership_Type", "Member", "Copy", "Loan", "Fine",
          "Hold", "Hold_Assignment", "Review", "Finds_Helpful", "Wants_To_Read"]


# ---------------------------------------------------------------------------
# Sign in
# ---------------------------------------------------------------------------
def member_account(member_id):
    r = fetch_row("SELECT member_id, CONCAT(first_name, ' ', last_name) AS name, email FROM Member "
                  "WHERE member_id = %s", (member_id,))
    return {"role": "Member", "member_id": int(r.member_id), "name": r["name"], "login": r.email}


def staff_account(staff_id, username):
    r = fetch_row("""SELECT s.staff_id, CONCAT(s.first_name, ' ', s.last_name) AS name,
                            l.branch_id, b.name AS branch_name,
                            EXISTS (SELECT 1 FROM Admin a WHERE a.staff_id = s.staff_id) AS is_admin
                     FROM Staff s
                     LEFT JOIN Librarian l ON l.staff_id = s.staff_id
                     LEFT JOIN Branch b    ON b.branch_id = l.branch_id
                     WHERE s.staff_id = %s""", (staff_id,))
    if r.is_admin:
        return {"role": "Admin", "staff_id": int(r.staff_id), "name": r["name"], "login": username}
    return {"role": "Librarian", "staff_id": int(r.staff_id), "name": r["name"], "login": username,
            "branch_id": int(r.branch_id), "branch_name": r.branch_name}


def authenticate(login, password):
    """Members sign in with their email, staff with their staff email or username. Which pages a
    user gets comes from the database: a Member row, or a Staff row that is a Librarian or an Admin."""
    login = login.strip()
    m = fetch_row("SELECT member_id, password_hash FROM Member WHERE email = %s", (login.lower(),))
    if m is not None and verify_password(password, m.password_hash):
        return member_account(m.member_id)
    s = fetch_row("""SELECT staff_id, password_hash FROM Staff
                     WHERE username = %s OR email = %s""", (login, login.lower()))
    if s is not None and verify_password(password, s.password_hash):
        return staff_account(s.staff_id, login)
    return None


def login_page():
    reading_width()
    _, mid, _ = st.columns([1, 1.4, 1])
    with mid:
        st.markdown(f"<div style='text-align:center;margin-top:24px'>{LOGO_SVG}</div>"
                    "<h1 style='text-align:center;padding-top:4px;margin-bottom:0'>ShelfShare</h1>"
                    "<p style='text-align:center;color:#6B6358;margin-bottom:20px'>Borrow books from 82 library "
                    "branches across Chicago,<br>and share what you think of them.</p>",
                    unsafe_allow_html=True)
        t_in, t_up = st.tabs(["Sign in", "Create account"])
        with t_in:
            with st.form("sign_in"):
                login = st.text_input("Email or username")
                password = st.text_input("Password", type="password")
                ok = st.form_submit_button("Sign in", type="primary", width="stretch")
            if ok:
                acct = authenticate(login, password)
                if acct is None:
                    st.error("Wrong email, username or password.")
                else:
                    sign_in(acct)
                    st.rerun()
        with t_up:
            _create_account()
        with st.expander("Demo accounts"):
            st.markdown("- **Members** from the data set: their email and the default password **123456**, "
                        "for example `brenda.adams.17641@example.com`.\n"
                        "- **Librarians**: every librarian signs in with their staff email and **123456**, and "
                        "works at their own branch, for example `robert.hicks.121@shelfshare.org` (Clearing). "
                        "The short name `librarian` is Kyle Powell at Albany Park.\n"
                        "- **Admin**: `admin` / 123456\n"
                        "- New readers can create their own account.")


def _create_account():
    st.write("New to the library? Create a membership and an online account in one step.")
    types = fetch("SELECT type_id, type_name, max_loans, loan_days, daily_fee FROM Membership_Type ORDER BY type_id")
    with st.form("register"):
        c1, c2 = st.columns(2)
        first = c1.text_input("First name")
        last = c2.text_input("Last name")
        email = c1.text_input("Email")
        phone = c2.text_input("Phone", placeholder="(312) 555-0100")
        with c1:
            branch_id = branch_picker("Home branch", "su_branch")
        labels = [f"{r.type_name}: up to {r.max_loans} loans, {r.loan_days} days, ${r.daily_fee}/day late fee"
                  for r in types.itertuples()]
        with c2:
            t_idx = st.selectbox("Membership type", range(len(types)), format_func=lambda i: labels[i])
        pw = c1.text_input("Password (at least 6 characters)", type="password")
        pw2 = c2.text_input("Repeat the password", type="password")
        ok = st.form_submit_button("Create account", type="primary")
    if not ok:
        return
    email = email.strip().lower()
    if not (first.strip() and last.strip() and phone.strip() and email):
        st.error("Please fill in every field.")
    elif not EMAIL_RE.match(email):
        st.error("Please enter a valid email address.")
    elif len(pw) < 6:
        st.error("The password needs at least 6 characters.")
    elif pw != pw2:
        st.error("The two passwords are different.")
    else:
        try:
            new_id = execute("""INSERT INTO Member (first_name, last_name, email, phone, join_date,
                                                    home_branch_id, type_id, password_hash)
                                VALUES (%s, %s, %s, %s, CURDATE(), %s, %s, %s)""",
                             (first.strip(), last.strip(), email, phone.strip(), branch_id,
                              int(types.iat[t_idx, 0]), hash_password(pw)))
        except mysql.connector.Error as err:
            msg = friendly_error(err)
            st.error(msg + (" Please sign in instead." if "already registered" in msg else ""))
        else:
            sign_in(member_account(new_id))
            st.rerun()


# ---------------------------------------------------------------------------
# Feature showcase
# ---------------------------------------------------------------------------
def showcase_page():
    st.title("ShelfShare feature showcase", anchor=False)
    st.markdown(
        "**Welcome to ShelfShare, a library lending and book review system** for 82 library branches "
        "across Chicago, built on MySQL. This page walks through what the application does, "
        "following the Step 3 requirements. Everything below runs live against the database."
    )
    t1, t2, t3, t4, t5 = st.tabs(["1. Queries", "2. Live data", "3. Inserts and rules", "4. The database",
                                  "5. Roles"])
    with t1:
        st.markdown("ShelfShare answers 12 questions, listed in English. Pick one, adjust its inputs, and "
                    "press **Run query**. Users never type SQL: the inputs are passed to a parameterized "
                    "statement, which you can see under *Show the SQL behind this query*.")
        query_panel([q["id"] for q in QUERIES], "all")
    with t2:
        st.markdown("Nothing is cached: every query opens a new connection and reads the current data. "
                    "Add a record somewhere else, press the button again, and the number changes.")
        if st.button("Count reviews now", type="primary"):
            n = fetch_value("SELECT COUNT(*) FROM Review")
            st.metric(f"Reviews in the database at {now()}", f"{n:,}")
    with t3:
        _inserts_and_rules()
    with t4:
        database_facts()
    with t5:
        st.markdown("After signing in, each user sees only the pages for their role:")
        st.markdown(
            "| Role | Signs in with | Pages |\n|---|---|---|\n"
            "| **Member** | email + password | Home (their books on loan and on hold, recommendations), Browse books "
            "(a page per book: copies on the shelf, holds, reviews, want-to-read), My account (loans and renewals, "
            "holds, fines, reviews, want-to-read, password) |\n"
            "| **Librarian** | staff email, or the username `librarian` | Dashboard, Circulation (check out, return, fines), Members, "
            "Collection (add copies, damaged or lost copies), Branch reports (Q3, Q6, Q8) |\n"
            "| **Admin** | staff email, or the username `admin` | Overview, Reports (Q4, Q5, Q6, Q9, Q10, Q12), Review moderation, Data |")
        st.markdown("Passwords are stored only as salted PBKDF2-SHA256 hashes (Member.password_hash and "
                    "Staff.password_hash). A member only ever sees their own loans, holds and fines (rule R22), "
                    "and a librarian works only with the copies of their own branch (rule R13).")


def _inserts_and_rules():
    st.markdown("Records are added from the role pages. Every insert and update is checked by the "
                "table constraints and by the business-rule triggers.")
    rows = [
        ("Create an account", "New reader", "INSERT Member"),
        ("Check out a copy", "Librarian", "INSERT Loan, and UPDATE Hold if the copy was set aside for this member "
                                          "(one transaction)"),
        ("Return a copy", "Librarian", "UPDATE Loan, INSERT Fine if late, and UPDATE Hold + INSERT Hold_Assignment "
                                       "for the next member waiting (one transaction)"),
        ("Return a copy damaged, or record it lost", "Librarian", "UPDATE Loan, UPDATE Copy and INSERT Fine "
                                                                  "(one transaction)"),
        ("Take a fine payment", "Librarian", "UPDATE Fine (sets paid_date)"),
        ("Add copies of a book", "Librarian", "INSERT Copy, and UPDATE Hold + INSERT Hold_Assignment for the members "
                                              "waiting (one transaction)"),
        ("Mark a copy damaged, lost or back in use", "Librarian", "UPDATE Copy, and UPDATE Hold + DELETE / INSERT "
                                                                  "Hold_Assignment if a hold changes copy (one transaction)"),
        ("Renew a loan", "Member", "UPDATE Loan (once, before the due date, if nobody is waiting for the book)"),
        ("Place a hold", "Member", "INSERT Hold, and UPDATE Hold + INSERT Hold_Assignment if a copy is on the shelf "
                                   "(one transaction)"),
        ("Cancel a hold", "Member", "UPDATE Hold"),
        ("Write a review", "Member", "INSERT Review and DELETE Wants_To_Read (one transaction)"),
        ("Mark a review as helpful", "Member", "INSERT Finds_Helpful"),
        ("Add a book to want-to-read", "Member", "INSERT Wants_To_Read"),
        ("Change the password", "Member", "UPDATE Member"),
        ("Register a member at the desk", "Librarian", "INSERT Member"),
        ("Hide a review", "Admin", "UPDATE Review"),
    ]
    st.markdown("| Action | Who | SQL |\n|---|---|---|\n"
                + "\n".join(f"| **{a}** | {w} | {s} |" for a, w, s in rows))
    st.subheader("Try to break a rule", anchor=False)
    st.markdown("Each button sends one statement that breaks a rule, using real rows from the database. "
                "It runs in a transaction that is always rolled back, so nothing changes.")
    demos = [
        ("Check out a copy that is already on loan", "trigger trg_loan_rules", _demo_copy_on_loan),
        ("A librarian checks out a copy of another branch", "trigger trg_loan_rules", _demo_other_branch),
        ("A member marks their own review as helpful", "trigger trg_helpful_not_own", _demo_own_review),
        ("Register a member with an email that is taken", "UNIQUE key uq_member_email", _demo_duplicate_email),
        ("Rate a book 6 stars", "CHECK constraint ck_review_rating", _demo_rating_six),
    ]
    for i, (label, rule, make) in enumerate(demos):
        with st.container(border=True):
            row = st.container(horizontal=True, vertical_alignment="center", horizontal_alignment="distribute")
            row.markdown(f"**{label}**  \nenforced by {rule}")
            if row.button("Try it", key=f"demo{i}", icon=":material/play_arrow:"):
                sql, params, what = make()
                err = try_and_roll_back(sql, params)
                st.caption(what)
                st.code(_inline(sql, params), language="sql", wrap_lines=True)
                if err is None:
                    st.warning("The database accepted it (and it was rolled back).")
                else:
                    st.error(f"MySQL refused it: error {err.errno} ({err.sqlstate}): {err.msg}", icon=":material/block:")


def _inline(sql, params):
    """The statement with its values filled in, for display only (it is executed with parameters)."""
    shown = " ".join(sql.split())
    for v in params:
        if isinstance(v, str) and v.startswith("pbkdf2_sha256$"):
            v = "<salted password hash>"
        shown = shown.replace("%s", f"'{v}'" if isinstance(v, str) else str(v), 1)
    return shown if len(shown) < 400 else shown[:400] + " …"


_LOAN_SQL = """INSERT INTO Loan (copy_id, member_id, librarian_id, checkout_date, due_date)
               VALUES (%s, %s, %s, CURDATE(), DATE_ADD(CURDATE(), INTERVAL 21 DAY))"""
_FREE_MEMBER = """(SELECT m.member_id FROM Member m WHERE NOT EXISTS
                     (SELECT 1 FROM Loan x WHERE x.member_id = m.member_id AND x.return_date IS NULL)
                   ORDER BY m.member_id LIMIT 1)"""


def _demo_copy_on_loan():
    r = fetch_row(f"""SELECT l.copy_id, b.title,
                             (SELECT staff_id FROM Librarian WHERE branch_id = c.branch_id
                               ORDER BY staff_id LIMIT 1) AS librarian,
                             {_FREE_MEMBER} AS member
                      FROM Loan l JOIN Copy c ON c.copy_id = l.copy_id JOIN Book b ON b.book_id = c.book_id
                      WHERE l.return_date IS NULL ORDER BY l.loan_id LIMIT 1""")
    return (_LOAN_SQL, (int(r.copy_id), int(r.member), int(r.librarian)),
            f"Tried: check out copy {r.copy_id} of “{r.title}”, which is on loan right now.")


def _demo_other_branch():
    r = fetch_row(f"""SELECT c.copy_id, b.title, br.name AS branch,
                             (SELECT l.staff_id FROM Librarian l WHERE l.branch_id <> c.branch_id
                               ORDER BY l.staff_id LIMIT 1) AS librarian,
                             {_FREE_MEMBER} AS member
                      FROM Copy c JOIN Book b ON b.book_id = c.book_id JOIN Branch br ON br.branch_id = c.branch_id
                      WHERE c.condition_status = 'active'
                        AND NOT EXISTS (SELECT 1 FROM Loan l WHERE l.copy_id = c.copy_id AND l.return_date IS NULL)
                      ORDER BY c.copy_id LIMIT 1""")
    return (_LOAN_SQL, (int(r.copy_id), int(r.member), int(r.librarian)),
            f"Tried: a librarian of another branch checks out copy {r.copy_id} of “{r.title}” ({r.branch}).")


def _demo_own_review():
    r = fetch_row("SELECT review_id, member_id FROM Review ORDER BY review_id LIMIT 1")
    return ("INSERT INTO Finds_Helpful (member_id, review_id) VALUES (%s, %s)",
            (int(r.member_id), int(r.review_id)),
            f"Tried: member {r.member_id} marks their own review {r.review_id} as helpful.")


def _demo_duplicate_email():
    r = fetch_row("SELECT email, home_branch_id, type_id, password_hash FROM Member ORDER BY member_id LIMIT 1")
    return ("""INSERT INTO Member (first_name, last_name, email, phone, home_branch_id, type_id, password_hash)
               VALUES ('Test', 'User', %s, '(312) 555-0100', %s, %s, %s)""",
            (r.email, int(r.home_branch_id), int(r.type_id), r.password_hash),
            f"Tried: register a new member with the email `{r.email}`.")


def _demo_rating_six():
    # The first member and the first book they have not reviewed (one member, so the unique index
    # on (member_id, book_id) answers the NOT EXISTS at once).
    r = fetch_row("""SELECT m.member_id, b.book_id, b.title
                     FROM (SELECT MIN(member_id) AS member_id FROM Member) m
                     JOIN Book b ON NOT EXISTS (SELECT 1 FROM Review r
                                                WHERE r.member_id = m.member_id AND r.book_id = b.book_id)
                     ORDER BY b.book_id LIMIT 1""")
    return ("INSERT INTO Review (member_id, book_id, rating) VALUES (%s, %s, 6)",
            (int(r.member_id), int(r.book_id)),
            f"Tried: member {r.member_id} rates “{r.title}” 6 out of 5.")


def database_facts():
    st.markdown("Read live from MySQL: the tables themselves and `information_schema`.")
    if st.button("Count records in every table", type="primary"):
        counts = fetch(" UNION ALL ".join(f"SELECT '{t}' AS table_name, COUNT(*) AS records FROM `{t}`"
                                          for t in TABLES))
        c1, c2, c3 = st.columns(3)
        c1.metric("Tables", len(TABLES))
        c2.metric("Records in all tables", f"{int(counts['records'].sum()):,}")
        c3.metric("Largest table: Review", f"{int(counts.loc[counts.table_name == 'Review', 'records'].iat[0]):,}")
        counts["records"] = counts["records"].map("{:,}".format)
        st.caption(f"Counted at {now()}.")
        show_table(counts.rename(columns={"table_name": "Table", "records": "Records"}), height=38 + 35 * len(counts))
    st.subheader("Constraints and triggers", anchor=False)
    cons = fetch("""SELECT constraint_type AS kind, COUNT(*) AS how_many FROM information_schema.TABLE_CONSTRAINTS
                    WHERE table_schema = DATABASE() GROUP BY constraint_type ORDER BY how_many DESC""")
    cols = st.columns(max(len(cons), 1))
    for col, r in zip(cols, cons.itertuples()):
        col.metric(f"{r.kind.title()} constraints", int(r.how_many))
    show_table(fetch("""SELECT trigger_name AS `trigger`, action_timing AS timing, event_manipulation AS event,
                               event_object_table AS on_table
                        FROM information_schema.TRIGGERS WHERE trigger_schema = DATABASE()
                        ORDER BY event_object_table, trigger_name"""))
    st.markdown(
        "Real data: [goodbooks-10k](https://github.com/zygmuntz/goodbooks-10k) (books, authors, ratings, "
        "to-read lists), [goodbooks-10k-extended](https://github.com/malcolmosh/goodbooks-10k-extended) (genres), "
        "[Goodreads-books on Kaggle](https://www.kaggle.com/datasets/jealousleopard/goodreadsbooks) and "
        "[Open Library](https://openlibrary.org/developers/api) (publishers and cover pictures), and the "
        "[City of Chicago library list](https://data.cityofchicago.org/Education/Libraries-Locations-Contact-Information-and-Usual-/x8fc-8rcq) "
        "(branches and hours). Staff, copies, loans, holds, fines and review details are generated."
    )
