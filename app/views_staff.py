"""Staff pages.
Librarian: Dashboard, Circulation (check out, return, fines), Members, Collection and
Branch reports, always for the librarian's own branch (rule R13).
Admin: Dashboard, Reports, Review moderation (rule R18) and Data."""
import uuid

import altair as alt
import mysql.connector
import streamlit as st

from auth import hash_password
from ui import (HOBBIT_SQL, account, book_picker, branch_picker, date_columns, execute,
                execute_update, fetch, fetch_row, fetch_value, fill_waiting_holds, flash, friendly_error, now,
                query_panel, set_aside, show_flash, show_table, stars, with_transaction)

DEFAULT_PASSWORD = "123456"      # members registered at the desk sign in with it, then change it
LATE_FEE_CAP = 30                # a late fee never goes above $30 per loan (same rule as the loader)
DAMAGE_FEE = 10.0                # suggested fees when a copy comes back damaged or is lost; the
LOST_FEE = 30.0                  # librarian can change them (the generated data uses $5-25 and $20-45)


# ---------------------------------------------------------------------------
# Librarian
# ---------------------------------------------------------------------------
def librarian_home():
    acct = account()
    bid = acct["branch_id"]
    manager = fetch_value("SELECT manager_id = %s FROM Branch WHERE branch_id = %s", (acct["staff_id"], bid))
    st.title(f"{acct['branch_name']} branch", anchor=False)
    k = fetch_row("""
        SELECT (SELECT COUNT(*) FROM Copy c WHERE c.branch_id = %(b)s AND c.condition_status = 'active') AS copies,
               (SELECT COUNT(*) FROM Loan l JOIN Copy c ON c.copy_id = l.copy_id
                 WHERE c.branch_id = %(b)s AND l.return_date IS NULL) AS on_loan,
               (SELECT COUNT(*) FROM Loan l JOIN Copy c ON c.copy_id = l.copy_id
                 WHERE c.branch_id = %(b)s AND l.return_date IS NULL AND l.due_date < CURDATE()) AS overdue,
               (SELECT COUNT(*) FROM Loan l JOIN Copy c ON c.copy_id = l.copy_id
                 WHERE c.branch_id = %(b)s AND l.checkout_date = CURDATE()) AS out_today,
               (SELECT COUNT(*) FROM `Hold` h WHERE h.pickup_branch_id = %(b)s AND h.status = 'waiting') AS waiting,
               (SELECT COUNT(*) FROM `Hold` h WHERE h.pickup_branch_id = %(b)s AND h.status = 'ready') AS ready""",
                  {"b": bid})
    st.caption(f"{acct['name']}, librarian{' and branch manager' if manager else ''} · {k.copies:,} copies in "
               f"the collection, {k.on_loan:,} on loan now · read from the database at {now()}")
    cols = st.columns(4)
    cols[0].metric(":material/schedule: Overdue", f"{k.overdue:,}", border=True)
    cols[1].metric(":material/inventory_2: Ready for pickup", f"{k.ready:,}", border=True)
    cols[2].metric(":material/hourglass_top: Holds waiting", f"{k.waiting:,}", border=True)
    cols[3].metric(":material/output: Checked out today", f"{k.out_today:,}", border=True)

    st.subheader("Overdue", anchor=False, help="The full list, with checkout dates, is query 3 under Branch reports.")
    show_table(fetch("""SELECT CONCAT(m.first_name, ' ', m.last_name) AS Member, b.title AS Book,
                               DATEDIFF(CURDATE(), l.due_date) AS `Days late`, m.phone AS Phone, c.barcode AS Barcode
                        FROM Loan l JOIN Copy c ON c.copy_id = l.copy_id
                        JOIN Member m ON m.member_id = l.member_id JOIN Book b ON b.book_id = c.book_id
                        WHERE c.branch_id = %s AND l.return_date IS NULL AND l.due_date < CURDATE()
                        ORDER BY l.due_date LIMIT 10""", (bid,)),
               "No overdue loans at this branch.")
    st.subheader("On the hold shelf", anchor=False,
                 help="Copies set aside for members' holds. Check them out to the member when they come in.")
    show_table(fetch("""SELECT CONCAT(m.first_name, ' ', m.last_name) AS Member, b.title AS Book,
                               c.barcode AS Barcode, DATE(h.placed_at) AS `Hold placed`
                        FROM `Hold` h JOIN Hold_Assignment ha ON ha.hold_id = h.hold_id
                        JOIN Copy c ON c.copy_id = ha.copy_id
                        JOIN Member m ON m.member_id = h.member_id JOIN Book b ON b.book_id = h.book_id
                        WHERE h.pickup_branch_id = %s AND h.status = 'ready'
                        ORDER BY h.placed_at LIMIT 10""", (bid,)),
               "No copies are waiting for pickup.")


def circulation():
    acct = account()
    st.title("Circulation", anchor=False)
    st.caption(f"Check copies out, take them back and take fine payments at {acct['branch_name']}.")
    show_flash("circ")
    t_out, t_in, t_fines = st.tabs(["Check out", "Return", "Fines"], key="circ_tab", on_change="rerun")
    with t_out:
        _checkout(acct)
    with t_in:
        _return(acct)
    with t_fines:
        _fines()


def _find_member(text):
    text = text.strip()
    if not text:
        return None
    where, value = ("m.member_id = %s", int(text)) if text.isdigit() else ("m.email = %s", text.lower())
    return fetch_row(f"""SELECT m.member_id, CONCAT(m.first_name, ' ', m.last_name) AS name, m.email,
                                t.type_name, t.max_loans,
                                (SELECT COUNT(*) FROM Loan l WHERE l.member_id = m.member_id
                                   AND l.return_date IS NULL) AS open_loans,
                                (SELECT COALESCE(SUM(f.amount), 0) FROM Fine f JOIN Loan l ON l.loan_id = f.loan_id
                                  WHERE l.member_id = m.member_id AND f.paid_date IS NULL) AS unpaid
                         FROM Member m JOIN Membership_Type t ON t.type_id = m.type_id
                         WHERE {where}""", (value,))


def _checkout(acct):
    bid = acct["branch_id"]
    c1, c2 = st.columns([1, 1.6], gap="large")
    with c1:
        st.markdown("**1. Member**")
        who = st.text_input("Member ID or email", key="co_member",
                            placeholder="For example 17641 or brenda.adams.17641@example.com")
        m = _find_member(who)
        if who.strip() and m is None:
            st.error("No member has this ID or email.")
        if m is not None:
            with st.container(border=True):
                st.markdown(f"**{m['name']}** · member {m.member_id}  \n{m.type_name} membership · "
                            f"{m.open_loans} of {m.max_loans} books on loan · unpaid fines ${m.unpaid:,.2f}")
            ready = fetch("""SELECT b.title, c.barcode FROM `Hold` h JOIN Hold_Assignment ha ON ha.hold_id = h.hold_id
                             JOIN Copy c ON c.copy_id = ha.copy_id JOIN Book b ON b.book_id = h.book_id
                             WHERE h.member_id = %s AND h.pickup_branch_id = %s AND h.status = 'ready'""",
                          (int(m.member_id), bid))
            if not ready.empty:
                st.info("Set aside for this member: " + "; ".join(f"{r.title} ({r.barcode})" for r in ready.itertuples())
                        + ".", icon=":material/inventory_2:")
    with c2:
        st.markdown("**2. Copy**")
        copies = fetch("""SELECT c.copy_id, c.barcode, b.title,
                                 CASE WHEN EXISTS (SELECT 1 FROM Loan l WHERE l.copy_id = c.copy_id
                                                    AND l.return_date IS NULL) THEN 'on loan'
                                      WHEN EXISTS (SELECT 1 FROM Hold_Assignment ha JOIN `Hold` h
                                                     ON h.hold_id = ha.hold_id
                                                    WHERE ha.copy_id = c.copy_id AND h.status = 'ready')
                                           THEN 'set aside for a hold'
                                      ELSE 'on the shelf' END AS status
                          FROM Copy c JOIN Book b ON b.book_id = c.book_id
                          WHERE c.branch_id = %s AND c.condition_status = 'active'
                          ORDER BY b.title, c.barcode""", (bid,))
        labels = [f"{r.title} · {r.barcode} · {r.status}" for r in copies.itertuples()]
        i = st.selectbox("Copy (type a title or barcode)", range(len(copies)), format_func=lambda k: labels[k],
                         key="co_copy", index=None, placeholder="Choose a copy of this branch")
        st.caption(f"Checked out by {acct['name']}. The due date follows the member's membership type.")
        go = st.button("Check out", type="primary", icon=":material/output:", disabled=m is None or i is None)
    if go:
        copy_id, title = int(copies.iat[i, 0]), copies.iat[i, 2]

        def work(cur):
            cur.execute("""INSERT INTO Loan (copy_id, member_id, librarian_id, checkout_date, due_date)
                           SELECT %s, m.member_id, %s, CURDATE(), DATE_ADD(CURDATE(), INTERVAL t.loan_days DAY)
                           FROM Member m JOIN Membership_Type t ON t.type_id = m.type_id
                           WHERE m.member_id = %s""", (copy_id, acct["staff_id"], int(m.member_id)))
            loan_id = cur.lastrowid
            # If the copy was set aside for this member's hold, the hold is now picked up.
            cur.execute("""UPDATE `Hold` SET status = 'picked_up'
                           WHERE member_id = %s AND status = 'ready'
                             AND hold_id IN (SELECT hold_id FROM Hold_Assignment WHERE copy_id = %s)""",
                        (int(m.member_id), copy_id))
            return loan_id, cur.rowcount

        try:
            loan_id, picked = with_transaction(work)
        except mysql.connector.Error as err:
            st.error(friendly_error(err), icon=":material/block:")
        else:
            due = fetch_value("SELECT due_date FROM Loan WHERE loan_id = %s", (loan_id,))
            flash("circ", "success", f"Loan {loan_id}: {title} to {m['name']}, due {due:%B %d, %Y}."
                  + (" Their hold on this book is now picked up." if picked else ""))
            st.session_state.pop("co_copy", None)        # the list changes, so start with no copy chosen
            st.rerun()


def _return(acct):
    bid = acct["branch_id"]
    loans = fetch("""SELECT l.loan_id, b.title, c.barcode, CONCAT(m.first_name, ' ', m.last_name) AS member,
                            l.due_date, GREATEST(DATEDIFF(CURDATE(), l.due_date), 0) AS days_late, t.daily_fee
                     FROM Loan l JOIN Copy c ON c.copy_id = l.copy_id JOIN Book b ON b.book_id = c.book_id
                     JOIN Member m ON m.member_id = l.member_id
                     JOIN Membership_Type t ON t.type_id = m.type_id
                     WHERE c.branch_id = %s AND l.return_date IS NULL
                     ORDER BY b.title, c.barcode""", (bid,))
    if loans.empty:
        st.info("No copies of this branch are on loan.")
        return
    labels = [f"{r.title} · {r.barcode} · {r.member}" for r in loans.itertuples()]
    i = st.selectbox("Copy being returned (type a title, barcode or member)", range(len(loans)),
                     format_func=lambda k: labels[k], key="rt_loan", index=None,
                     placeholder=f"{len(loans)} copies of this branch are on loan")
    if i is None:
        return
    r = loans.iloc[i]
    fee = min(float(r.daily_fee) * int(r.days_late), LATE_FEE_CAP)
    if r.days_late and fee > 0:
        st.warning(f"Due {r.due_date:%B %d, %Y}, so {r.days_late} day{'s' if r.days_late != 1 else ''} late. "
                   f"A late fee of ${fee:,.2f} will be added (${r.daily_fee} a day, at most ${LATE_FEE_CAP}).",
                   icon=":material/schedule:")
    else:
        st.caption(f"Due {r.due_date:%B %d, %Y}: returned on time, no late fee.")
    conditions = {"good": "Returned in good condition", "damaged": "Returned damaged",
                  "lost": "Reported lost by the member"}
    cond = st.radio("Condition", list(conditions), format_func=conditions.get, horizontal=True, key="rt_cond")
    charge = 0.0
    if cond != "good":
        charge = st.number_input("Damage fee ($)" if cond == "damaged" else "Replacement fee ($)",
                                 min_value=1.0, max_value=100.0, step=1.0, format="%.2f", key=f"rt_fee_{cond}",
                                 value=DAMAGE_FEE if cond == "damaged" else LOST_FEE)
        st.caption(f"The copy is marked {cond} and taken out of circulation, and the fee is added to "
                   f"{r.member}'s account. It can be put back into use later under Collection.")
    label = {"good": "Return this copy", "damaged": "Return as damaged", "lost": "Record as lost"}[cond]
    if st.button(label, type="primary", icon=":material/input:", key=f"rt_go_{cond}"):
        loan_id = int(r.loan_id)

        def work(cur):
            cur.execute("UPDATE Loan SET return_date = CURDATE() WHERE loan_id = %s AND return_date IS NULL",
                        (loan_id,))
            if cur.rowcount == 0:
                return None
            # Late fee: days late x the daily fee of the member's type, at most $30.
            cur.execute("""INSERT INTO Fine (loan_id, fine_number, amount, reason, issued_date)
                           SELECT l.loan_id,
                                  (SELECT COALESCE(MAX(f.fine_number), 0) + 1 FROM Fine f WHERE f.loan_id = l.loan_id),
                                  LEAST(DATEDIFF(l.return_date, l.due_date) * t.daily_fee, %s), 'late', l.return_date
                           FROM Loan l JOIN Member m ON m.member_id = l.member_id
                           JOIN Membership_Type t ON t.type_id = m.type_id
                           WHERE l.loan_id = %s AND l.return_date > l.due_date AND t.daily_fee > 0""",
                        (LATE_FEE_CAP, loan_id))
            fined = cur.rowcount
            if cond != "good":
                # Damaged or lost: the copy leaves circulation and the member pays a fee.
                cur.execute("""UPDATE Copy SET condition_status = %s
                               WHERE copy_id = (SELECT copy_id FROM Loan WHERE loan_id = %s)""", (cond, loan_id))
                cur.execute("""INSERT INTO Fine (loan_id, fine_number, amount, reason, issued_date)
                               SELECT %s, COALESCE(MAX(fine_number), 0) + 1, %s, %s, CURDATE()
                               FROM Fine WHERE loan_id = %s""", (loan_id, charge, cond, loan_id))
                return fined, None
            # The copy goes to the first member waiting for this book at this branch, if any.
            cur.execute("""SELECT h.hold_id, CONCAT(m.first_name, ' ', m.last_name), c.copy_id
                           FROM Loan l JOIN Copy c ON c.copy_id = l.copy_id
                           JOIN `Hold` h ON h.book_id = c.book_id AND h.pickup_branch_id = c.branch_id
                           JOIN Member m ON m.member_id = h.member_id
                           WHERE l.loan_id = %s AND h.status = 'waiting' AND c.condition_status = 'active'
                           ORDER BY h.placed_at, h.hold_id LIMIT 1""", (loan_id,))
            nxt = cur.fetchone()
            if nxt:
                set_aside(cur, nxt[0], nxt[2])
            return fined, nxt[1] if nxt else None

        try:
            result = with_transaction(work)
        except mysql.connector.Error as err:
            st.error(friendly_error(err), icon=":material/block:")
            return
        if result is None:
            flash("circ", "error", "This loan was already returned.")
        else:
            fined, holder = result
            if cond == "lost":
                msg = f"{r.title} ({r.barcode}) is recorded as lost and the loan is closed."
            else:
                msg = f"{r.title} ({r.barcode}) is returned{' damaged' if cond == 'damaged' else ''}."
            if fined:
                msg += f" A late fee of ${fee:,.2f} was added to {r.member}'s account."
            if cond != "good":
                msg += (f" A {'damage' if cond == 'damaged' else 'replacement'} fee of ${charge:,.2f} was added, "
                        f"and the copy is out of circulation.")
            else:
                msg += (f" Put it on the hold shelf: it is now set aside for {holder}." if holder
                        else " Nobody is waiting for it, so it goes back on the shelf.")
            flash("circ", "success", msg)
        st.session_state.pop("rt_loan", None)            # the list changes, so start with no loan chosen
        st.session_state.pop("rt_cond", None)
        st.rerun()


def _fines():
    """Takes a fine payment at the desk. Fines can be paid at any branch, for loans of any branch."""
    who = st.text_input("Member ID or email", key="fn_member",
                        placeholder="For example 17641 or brenda.adams.17641@example.com")
    m = _find_member(who)
    if who.strip() and m is None:
        st.error("No member has this ID or email.")
    if m is None:
        st.caption("Members can pay their fines at any branch, for loans of any branch.")
        return
    mid = int(m.member_id)
    with st.container(border=True):
        st.markdown(f"**{m['name']}** · member {mid}  \n{m.type_name} membership · unpaid fines ${m.unpaid:,.2f}")
    fines = fetch("""SELECT f.loan_id, f.fine_number, b.title AS Book, br.name AS Branch, f.reason AS Reason,
                            f.issued_date AS Issued, f.amount AS Amount
                     FROM Fine f JOIN Loan l ON l.loan_id = f.loan_id
                     JOIN Copy c ON c.copy_id = l.copy_id JOIN Book b ON b.book_id = c.book_id
                     JOIN Branch br ON br.branch_id = c.branch_id
                     WHERE l.member_id = %s AND f.paid_date IS NULL
                     ORDER BY f.issued_date, f.loan_id, f.fine_number""", (mid,))
    if fines.empty:
        st.success("This member has no unpaid fines.", icon=":material/check_circle:")
        return
    st.caption("Select the fines being paid now. With no rows selected, all of them are paid.")
    shown = fines.drop(columns=["loan_id", "fine_number"])
    shown["Amount"] = shown["Amount"].astype(float)
    # A new key after each payment starts the next payment with no rows selected.
    key = f"fn_rows_{mid}_{st.session_state.get('fn_paid', 0)}"
    event = st.dataframe(shown, hide_index=True, width="stretch", on_select="rerun", selection_mode="multi-row",
                         key=key, height=min(38 + 35 * len(shown), 460),
                         column_config={**date_columns("Issued"),
                                        "Amount": st.column_config.NumberColumn(format="$%.2f")})
    rows = sorted(event.selection.rows) or list(range(len(fines)))
    total = float(shown["Amount"].iloc[rows].sum())
    st.markdown(f"Paying now: **${total:,.2f}** for {len(rows)} fine{'s' if len(rows) != 1 else ''}.")
    if st.button("Record payment", type="primary", icon=":material/payments:", key="fn_pay"):
        keys = [(int(fines.iat[i, 0]), int(fines.iat[i, 1])) for i in rows]
        n = execute_update(f"""UPDATE Fine f JOIN Loan l ON l.loan_id = f.loan_id
                               SET f.paid_date = CURDATE()
                               WHERE l.member_id = %s AND f.paid_date IS NULL
                                 AND (f.loan_id, f.fine_number) IN ({", ".join(["(%s, %s)"] * len(keys))})""",
                           (mid, *[v for k in keys for v in k]))
        flash("circ", "success", f"Payment recorded: {n} fine{'s' if n != 1 else ''}, ${total:,.2f}, "
                                 f"from {m['name']}. Today's date is saved as the payment date.")
        st.session_state["fn_paid"] = st.session_state.get("fn_paid", 0) + 1
        st.rerun()


def members():
    acct = account()
    st.title("Members", anchor=False)
    show_flash("members")
    t_find, t_new = st.tabs(["Find a member", "Register a new member"], key="members_tab", on_change="rerun")
    with t_find:
        text = st.text_input("Name, email or member ID", key="mb_find", placeholder="For example Adams").strip()
        if text:
            like = f"%{text}%"
            show_table(fetch("""SELECT m.member_id AS ID, CONCAT(m.first_name, ' ', m.last_name) AS Name,
                                       m.email AS Email, m.phone AS Phone, t.type_name AS Type,
                                       br.name AS `Home branch`,
                                       (SELECT COUNT(*) FROM Loan l WHERE l.member_id = m.member_id
                                          AND l.return_date IS NULL) AS `On loan`,
                                       (SELECT COALESCE(SUM(f.amount), 0) FROM Fine f JOIN Loan l ON l.loan_id = f.loan_id
                                         WHERE l.member_id = m.member_id AND f.paid_date IS NULL) AS `Unpaid fines`
                                FROM Member m JOIN Membership_Type t ON t.type_id = m.type_id
                                JOIN Branch br ON br.branch_id = m.home_branch_id
                                WHERE m.member_id = %s OR m.email LIKE %s
                                   OR CONCAT(m.first_name, ' ', m.last_name) LIKE %s
                                ORDER BY m.last_name, m.first_name LIMIT 25""",
                             (int(text) if text.isdigit() else -1, like, like)),
                       "No member matches.",
                       column_config={"ID": st.column_config.NumberColumn(format="%d"),
                                      "Unpaid fines": st.column_config.NumberColumn(format="$%.2f")})
            st.caption("At most 25 matches are shown.")
    with t_new:
        _register_member(acct["branch_id"])


def _register_member(branch_id):
    st.caption(f"The new member signs in with their email and the password {DEFAULT_PASSWORD}, and can change "
               "it under My account. Only the salted hash of the password is stored.")
    types = fetch("SELECT type_id, type_name, max_loans, loan_days, daily_fee FROM Membership_Type ORDER BY type_id")
    with st.form("new_member"):
        c1, c2 = st.columns(2)
        first = c1.text_input("First name")
        last = c2.text_input("Last name")
        email = c1.text_input("Email")
        phone = c2.text_input("Phone", placeholder="(312) 555-0100")
        with c1:
            home_id = branch_picker("Home branch", "nm_branch", branch_id)
        t_labels = [f"{r.type_name}: up to {r.max_loans} books, {r.loan_days} days, ${r.daily_fee} a day late fee"
                    for r in types.itertuples()]
        t_idx = c2.selectbox("Membership type", range(len(types)), format_func=lambda i: t_labels[i])
        submitted = st.form_submit_button("Register member", type="primary")
    if submitted:
        if not (first.strip() and last.strip() and email.strip() and phone.strip()):
            st.error("Please fill in every field.")
            return
        try:
            new_id = execute("""INSERT INTO Member (first_name, last_name, email, phone, join_date,
                                                    home_branch_id, type_id, password_hash)
                                VALUES (%s, %s, %s, %s, CURDATE(), %s, %s, %s)""",
                             (first.strip(), last.strip(), email.strip().lower(), phone.strip(),
                              home_id, int(types.iat[t_idx, 0]), hash_password(DEFAULT_PASSWORD)))
        except mysql.connector.Error as err:
            st.error(friendly_error(err))
        else:
            flash("members", "success", f"{first.strip()} {last.strip()} is registered as member {new_id}.")
            st.rerun()


def collection():
    """The copies of the librarian's branch: add new copies, and mark copies damaged, lost or back in use."""
    acct = account()
    bid = acct["branch_id"]
    st.title("Collection", anchor=False)
    k = fetch_row("""SELECT COALESCE(SUM(condition_status = 'active'), 0) AS active,
                            COALESCE(SUM(condition_status = 'damaged'), 0) AS damaged,
                            COALESCE(SUM(condition_status = 'lost'), 0) AS lost
                     FROM Copy WHERE branch_id = %s""", (bid,))
    st.caption(f"Copies held at {acct['branch_name']}: {int(k.active):,} in use, {int(k.damaged):,} damaged, "
               f"{int(k.lost):,} lost.")
    show_flash("coll")
    busiest = fetch_value("""SELECT book_id FROM `Hold` WHERE pickup_branch_id = %s AND status = 'waiting'
                             GROUP BY book_id ORDER BY COUNT(*) DESC, book_id LIMIT 1""", (bid,))
    book_id = book_picker("Book", "coll_book", None if busiest is None else int(busiest))
    title = fetch_value("SELECT title FROM Book WHERE book_id = %s", (book_id,))
    copies = fetch("""SELECT c.copy_id, c.barcode AS Barcode, c.acquired_date AS Acquired,
                             c.condition_status AS `Condition`,
                             CASE WHEN c.condition_status <> 'active' THEN 'Out of circulation'
                                  WHEN l.loan_id IS NOT NULL THEN CONCAT('On loan to ', lm.first_name, ' ',
                                       lm.last_name, ', due ', DATE_FORMAT(l.due_date, '%b %e'))
                                  WHEN h.hold_id IS NOT NULL THEN CONCAT('Set aside for ', hm.first_name, ' ',
                                       hm.last_name)
                                  ELSE 'On the shelf' END AS Status,
                             l.loan_id IS NOT NULL AS on_loan
                      FROM Copy c
                      LEFT JOIN Loan l ON l.copy_id = c.copy_id AND l.return_date IS NULL
                      LEFT JOIN Member lm ON lm.member_id = l.member_id
                      LEFT JOIN (Hold_Assignment ha JOIN `Hold` h ON h.hold_id = ha.hold_id AND h.status = 'ready')
                             ON ha.copy_id = c.copy_id
                      LEFT JOIN Member hm ON hm.member_id = h.member_id
                      WHERE c.book_id = %s AND c.branch_id = %s
                      ORDER BY c.copy_id""", (book_id, bid))
    waiting = fetch_value("""SELECT COUNT(*) FROM `Hold` WHERE book_id = %s AND pickup_branch_id = %s
                             AND status = 'waiting'""", (book_id, bid))
    st.subheader(f"Copies of {title} here", anchor=False)
    st.caption(f"{waiting} member{'s are' if waiting != 1 else ' is'} waiting for this book at this branch.")
    show_table(copies.drop(columns=["copy_id", "on_loan"]), "This branch has no copies of this book yet.",
               column_config=date_columns("Acquired"))

    c1, c2 = st.columns(2, gap="large")
    with c1, st.container(border=True):
        st.markdown("**Add copies**")
        n = int(st.number_input("How many new copies", min_value=1, max_value=10, value=1, step=1, key="coll_n"))
        st.caption("New copies get the next barcodes and today's date. If members are waiting for this book "
                   "here, the new copies are set aside for them first.")
        if st.button("Add copies", type="primary", icon=":material/add:", key="coll_add"):
            _add_copies(bid, book_id, title, n)
    with c2, st.container(border=True):
        st.markdown("**Change a copy's condition**")
        free = copies[~copies["on_loan"].astype(bool)].reset_index(drop=True)
        if free.empty:
            st.caption("Every copy of this book here is on loan. A copy on loan is marked damaged or lost when "
                       "it comes back, under Circulation, Return.")
            return
        labels = [f"{r.Barcode} · {r.Condition} · {r.Status}" for r in free.itertuples()]
        v = st.session_state.get("coll_v", 0)       # new widgets after each change, so labels stay current
        i = st.selectbox("Copy", range(len(free)), format_func=lambda j: labels[j], key=f"coll_copy_{book_id}_{v}")
        current = free.at[i, "Condition"]
        names = {"active": "Back in use (repaired or found)", "damaged": "Damaged", "lost": "Lost (missing)"}
        new = st.radio("New condition", [c for c in names if c != current], format_func=names.get,
                       horizontal=True, key=f"coll_cond_{book_id}_{v}_{i}")
        st.caption("Copies on loan are not listed: they are marked damaged or lost when they come back, under "
                   "Circulation, Return.")
        if st.button("Save condition", type="primary", icon=":material/save:"):
            _change_condition(bid, book_id, int(free.at[i, "copy_id"]), free.at[i, "Barcode"], new)


def _add_copies(bid, book_id, title, n):
    def work(cur):
        barcodes = []
        for _ in range(n):
            # The barcode contains the new copy_id (31 + branch + copy, as in the loaded data), so the row
            # is added with a temporary unique barcode first and then given its real one.
            cur.execute("""INSERT INTO Copy (barcode, book_id, branch_id, acquired_date)
                           VALUES (%s, %s, %s, CURDATE())""", ("N" + uuid.uuid4().hex[:11], book_id, bid))
            copy_id = cur.lastrowid
            barcode = f"31{bid:03d}{copy_id:07d}"
            cur.execute("UPDATE Copy SET barcode = %s WHERE copy_id = %s", (barcode, copy_id))
            barcodes.append(barcode)
        return barcodes, fill_waiting_holds(cur, book_id, bid)

    try:
        barcodes, given = with_transaction(work)
    except mysql.connector.Error as err:
        st.error(friendly_error(err), icon=":material/block:")
        return
    msg = f"Added {len(barcodes)} cop{'ies' if len(barcodes) != 1 else 'y'} of {title}: {', '.join(barcodes)}."
    if given:
        msg += f" Set aside for the members waiting: {', '.join(given)}."
    flash("coll", "success", msg)
    st.session_state["coll_v"] = st.session_state.get("coll_v", 0) + 1
    st.rerun()


def _change_condition(bid, book_id, copy_id, barcode, new):
    def work(cur):
        cur.execute("""UPDATE Copy c SET c.condition_status = %s
                       WHERE c.copy_id = %s AND c.branch_id = %s
                         AND NOT EXISTS (SELECT 1 FROM Loan l WHERE l.copy_id = c.copy_id AND l.return_date IS NULL)""",
                    (new, copy_id, bid))
        if cur.rowcount == 0:
            return None
        moved = None
        if new != "active":
            # If the copy was set aside for a hold, that hold waits again (keeping its place in line).
            cur.execute("""SELECT h.hold_id, CONCAT(m.first_name, ' ', m.last_name)
                           FROM Hold_Assignment ha JOIN `Hold` h ON h.hold_id = ha.hold_id
                           JOIN Member m ON m.member_id = h.member_id
                           WHERE ha.copy_id = %s AND h.status = 'ready'""", (copy_id,))
            held = cur.fetchone()
            if held:
                cur.execute("DELETE FROM Hold_Assignment WHERE hold_id = %s", (held[0],))
                cur.execute("UPDATE `Hold` SET status = 'waiting' WHERE hold_id = %s", (held[0],))
                moved = held[1]
        return moved, fill_waiting_holds(cur, book_id, bid)

    try:
        result = with_transaction(work)
    except mysql.connector.Error as err:
        st.error(friendly_error(err), icon=":material/block:")
        return
    if result is None:
        flash("coll", "error", "This copy could not be changed: it is on loan now.")
    else:
        moved, given = result
        msg = f"Copy {barcode} is now {'back in use' if new == 'active' else new}."
        if moved:
            msg += (f" It was set aside for {moved}; another copy is set aside for them instead." if moved in given
                    else f" It was set aside for {moved}, whose hold is waiting again, keeping its place in line.")
        others = [g for g in given if g != moved]
        if others:
            msg += f" Set aside for the members waiting: {', '.join(others)}."
        flash("coll", "success", msg)
    st.session_state["coll_v"] = st.session_state.get("coll_v", 0) + 1
    st.rerun()


def branch_reports():
    acct = account()
    bid = acct["branch_id"]
    st.title("Branch reports", anchor=False)
    st.caption(f"Queries 3, 6 and 8 for {acct['branch_name']}. The branch comes from your account.")
    busiest = fetch_value("""SELECT book_id FROM `Hold` WHERE pickup_branch_id = %s AND status = 'waiting'
                             GROUP BY book_id ORDER BY COUNT(*) DESC, book_id LIMIT 1""", (bid,))
    query_panel([3, 6, 8], "lib", fixed={"branch_id": bid},
                fixed_notes={"branch_id": f"Branch: {acct['branch_name']} (your branch)"},
                defaults={"book_id": None if busiest is None else int(busiest)})


# ---------------------------------------------------------------------------
# Admin
# ---------------------------------------------------------------------------
def admin_home():
    acct = account()
    st.title("Library overview", anchor=False)
    k = fetch_row("""
        SELECT (SELECT COUNT(*) FROM Member) AS members,
               (SELECT COUNT(*) FROM Book) AS books,
               (SELECT COUNT(*) FROM Copy WHERE condition_status = 'active') AS copies,
               (SELECT COUNT(*) FROM Loan WHERE return_date IS NULL) AS on_loan,
               (SELECT COUNT(*) FROM Loan WHERE return_date IS NULL AND due_date < CURDATE()) AS overdue,
               (SELECT COUNT(*) FROM `Hold` WHERE status = 'waiting') AS waiting,
               (SELECT COALESCE(SUM(amount), 0) FROM Fine WHERE paid_date IS NULL) AS unpaid""")
    st.caption(f"{acct['name']}, admin · 82 branches, {k.members:,} members, {k.books:,} books, {k.copies:,} copies"
               f" · read from the database at {now()}")
    cols = st.columns(4)
    cols[0].metric(":material/output: On loan now", f"{k.on_loan:,}", border=True)
    cols[1].metric(":material/schedule: Overdue", f"{k.overdue:,}", border=True)
    cols[2].metric(":material/hourglass_top: Holds waiting", f"{k.waiting:,}", border=True)
    cols[3].metric(":material/payments: Unpaid fines", f"${k.unpaid:,.0f}", border=True)

    left, right = st.columns([1.6, 1], gap="large")
    with left:
        st.subheader("Checkouts per month", anchor=False)
        per_month = fetch("""SELECT DATE_FORMAT(checkout_date, '%Y-%m') AS month,
                                    DATE_FORMAT(MIN(checkout_date), '%b %Y') AS label,
                                    DATE_FORMAT(MIN(checkout_date), '%Y-%m') = DATE_FORMAT(CURDATE(), '%Y-%m') AS partial,
                                    COUNT(*) AS checkouts
                             FROM Loan
                             WHERE checkout_date >= DATE_SUB(DATE_FORMAT(CURDATE(), '%Y-%m-01'), INTERVAL 12 MONTH)
                             GROUP BY month ORDER BY month""")
        per_month["checkouts"] = per_month["checkouts"].astype(int)
        per_month["partial"] = per_month["partial"].astype(bool)
        per_month["label"] = [f"{lab} (so far)" if p else lab for lab, p in zip(per_month["label"], per_month["partial"])]
        chart = (alt.Chart(per_month)
                 .mark_bar(cornerRadiusTopLeft=4, cornerRadiusTopRight=4)
                 .encode(x=alt.X("label:N", sort=alt.SortField("month"), title=None,
                                 axis=alt.Axis(labelAngle=-40, labelColor="#5F584E")),
                         y=alt.Y("checkouts:Q", title="Checkouts",
                                 axis=alt.Axis(grid=True, gridOpacity=0.35, labelColor="#5F584E")),
                         color=alt.value("#168A6E"),
                         opacity=alt.condition(alt.datum.partial, alt.value(0.4), alt.value(1.0)),
                         tooltip=[alt.Tooltip("label:N", title="Month"),
                                  alt.Tooltip("checkouts:Q", title="Checkouts", format=",")])
                 .properties(height=300))
        st.altair_chart(chart, width="stretch")
        st.caption("The pale bar is the current month, which is not over yet.")
        with st.expander("Show the numbers"):
            show_table(per_month[["label", "checkouts"]].rename(columns={"label": "Month", "checkouts": "Checkouts"}))
    with right:
        st.subheader("Busiest branches, last 30 days", anchor=False)
        show_table(fetch("""SELECT br.name AS Branch, COUNT(*) AS Checkouts
                            FROM Loan l JOIN Copy c ON c.copy_id = l.copy_id JOIN Branch br ON br.branch_id = c.branch_id
                            WHERE l.checkout_date >= DATE_SUB(CURDATE(), INTERVAL 30 DAY)
                            GROUP BY br.branch_id, br.name ORDER BY Checkouts DESC LIMIT 8"""))


def admin_reports():
    st.title("Reports", anchor=False)
    st.caption("Queries 4, 5, 6, 9, 10 and 12 cover all branches.")
    query_panel([4, 5, 6, 9, 10, 12], "adm")


def moderate_reviews():
    acct = account()
    st.title("Review moderation", anchor=False)
    st.caption("A hidden review stays in the database with the admin who hid it and the date, but it no longer "
               "counts toward the book's average rating and no longer appears on the book's page.")
    show_flash("mod")
    book_id = book_picker("Book", "mod_book", fetch_value(HOBBIT_SQL))
    avg = _average(book_id)
    st.markdown(f"Average rating now: **{avg.avg_rating}** from {int(avg.reviews):,} visible reviews")
    revs = fetch("""SELECT r.review_id, CONCAT(m.first_name, ' ', m.last_name) AS reviewer,
                           r.rating, r.review_date, r.review_text
                    FROM Review r JOIN Member m ON m.member_id = r.member_id
                    WHERE r.book_id = %s AND r.hidden_by IS NULL AND r.review_text IS NOT NULL
                    ORDER BY r.rating, r.review_date DESC
                    LIMIT 30""", (book_id,))
    if revs.empty:
        st.info("This book has no visible written reviews.")
    else:
        labels = [f"#{r.review_id} · {r.reviewer} · {r.rating}★ · {r.review_date}" for r in revs.itertuples()]
        pick = st.selectbox("Visible written reviews, lowest rating first", range(len(revs)),
                            format_func=lambda i: labels[i], key="mod_review")
        with st.container(border=True):
            r = revs.iloc[pick]
            st.markdown(f"**{r.reviewer}** · {stars(r.rating)} · {r.review_date:%b %d, %Y}")
            st.write(r.review_text)
        if st.button("Hide this review", type="primary", icon=":material/visibility_off:"):
            review_id = int(r.review_id)
            try:
                n = execute_update("""UPDATE Review SET hidden_by = %s, hidden_date = CURDATE()
                                      WHERE review_id = %s AND hidden_by IS NULL""",
                                   (acct["staff_id"], review_id))
            except mysql.connector.Error as err:
                st.error(friendly_error(err))
            else:
                if not n:
                    flash("mod", "error", "This review is already hidden.")
                else:
                    after = _average(book_id)
                    flash("mod", "success", f"Review #{review_id} is hidden. Average rating: {avg.avg_rating} from "
                                            f"{int(avg.reviews):,} reviews → {after.avg_rating} from "
                                            f"{int(after.reviews):,} reviews.")
                st.rerun()
    st.subheader("Hidden reviews of this book")
    show_table(fetch("""SELECT r.review_id AS Review, CONCAT(m.first_name, ' ', m.last_name) AS Reviewer,
                               r.rating AS Rating, r.review_text AS Text, r.hidden_date AS Hidden,
                               CONCAT(s.first_name, ' ', s.last_name) AS `Hidden by`
                        FROM Review r
                        JOIN Member m ON m.member_id = r.member_id
                        JOIN Staff s  ON s.staff_id = r.hidden_by
                        WHERE r.book_id = %s
                        ORDER BY r.hidden_date DESC, r.review_id DESC""", (book_id,)),
               "No review of this book is hidden.")


def _average(book_id):
    return fetch_row("""SELECT ROUND(AVG(rating), 3) AS avg_rating, COUNT(*) AS reviews
                        FROM Review WHERE book_id = %s AND hidden_by IS NULL""", (book_id,))


def admin_data():
    from views_public import database_facts
    st.title("Data")
    database_facts()
