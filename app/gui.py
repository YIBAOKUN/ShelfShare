"""
ShelfShare - Step 3 / Part C: interactive GUI (Streamlit, runs in the browser).

    streamlit run app/gui.py

Users sign in first: members with their email, staff with their username. The top menu then
shows only the pages for their role (Member, Librarian or Admin). The Feature showcase can be
opened with or without signing in. Every query is sent to MySQL when a page is drawn or a
button is pressed; results are never cached, so the pages always show the current data.
st.session_state only remembers who is signed in. Users pick queries and inputs from lists
and forms; they never type SQL.
"""
import os

import mysql.connector
import streamlit as st

import ui
from ui import account, fetch_value, sign_out
from views_member import browse, member_home, my_account
from views_public import login_page, showcase_page
from views_staff import (admin_data, admin_home, admin_reports, branch_reports, circulation, collection,
                         librarian_home, members, moderate_reviews)

HERE = os.path.dirname(os.path.abspath(__file__))
st.set_page_config(page_title="ShelfShare", page_icon=os.path.join(HERE, "static", "icon.svg"), layout="wide")
st.logo(os.path.join(HERE, "static", "logo.svg"), size="large")
# Layout rules for different screens: on shorter laptop screens (1366x768 at 16:9, 1440x900 at 16:10)
# the space above the page title is smaller, so more of the page fits without scrolling. On wide
# monitors every page stops growing at 1840 px, and member pages at 1680 px (ui.reading_width).
st.html("""<style>
.stMainBlockContainer { max-width: 1840px; margin: 0 auto; } 
@media (max-height: 880px) {
  .stMainBlockContainer { padding-top: 72px; }
  .stMainBlockContainer h1 { font-size: 2.25rem; padding-top: .5rem; }
}
@media (max-width: 1280px) {
  .stMainBlockContainer { padding-left: 2rem; padding-right: 2rem; }
}
</style>""")

try:
    fetch_value("SELECT 1 FROM Book LIMIT 1")
except mysql.connector.Error as err:
    st.title("ShelfShare")
    st.error(f"Cannot reach the ShelfShare database ({err.msg}). Check that MySQL is running, that the "
             "user and password in config.ini are correct, and that sql/01_schema.sql and app/loader.py "
             "have been run.")
    st.stop()


def log_out():
    sign_out()
    st.rerun()


acct = account()
showcase = st.Page(showcase_page, title="Feature showcase", icon=":material/fact_check:", url_path="showcase")

if acct is None:
    pages = [st.Page(login_page, title="Sign in", icon=":material/login:", default=True), showcase]
else:
    if acct["role"] == "Member":
        browse_page = st.Page(browse, title="Browse books", icon=":material/menu_book:", url_path="browse")
        ui.PAGES["browse"] = browse_page
        pages = [st.Page(member_home, title="Home", icon=":material/home:", default=True),
                 browse_page,
                 st.Page(my_account, title="My account", icon=":material/person:", url_path="account")]
    elif acct["role"] == "Librarian":
        pages = [st.Page(librarian_home, title="Dashboard", icon=":material/space_dashboard:", default=True),
                 st.Page(circulation, title="Circulation", icon=":material/sync_alt:", url_path="circulation"),
                 st.Page(members, title="Members", icon=":material/group:", url_path="members"),
                 st.Page(collection, title="Collection", icon=":material/library_books:", url_path="collection"),
                 st.Page(branch_reports, title="Branch reports", icon=":material/assignment:", url_path="reports")]
    else:
        pages = [st.Page(admin_home, title="Overview", icon=":material/space_dashboard:", default=True),
                 st.Page(admin_reports, title="Reports", icon=":material/analytics:", url_path="reports"),
                 st.Page(moderate_reviews, title="Review moderation", icon=":material/shield:",
                         url_path="moderation"),
                 st.Page(admin_data, title="Data", icon=":material/database:", url_path="data")]
    pages += [showcase, st.Page(log_out, title="Log out", icon=":material/logout:",
                                url_path="logout")]

st.navigation(pages, position="top").run()
