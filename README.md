# ShelfShare — Step 3 (MySQL + Python)

Library lending and book review system. MPCS 53001, Team 6.

```
ShelfShare/
├── config.example.ini      MySQL connection settings: copy it to config.ini and put your user / password
├── requirements.txt
├── .streamlit/config.toml  GUI theme (colours, fonts); used when Streamlit is started from this folder
├── sql/
│   ├── 01_schema.sql       Part A: database, tables, keys, constraints
│   ├── 02_triggers.sql     business rules as triggers (the loader installs them after the bulk load)
│   ├── 03_checks.sql       sanity checks on the loaded data (every row should show 0)
│   └── queries.sql         the 12 queries with example inputs (generated from app/queries.py)
├── app/
│   ├── loader.py           Part B: read, preprocess, generate, INSERT
│   ├── fetch_publishers.py looks up missing publishers on Open Library (run once before the loader)
│   ├── fetch_covers.py     downloads a cover picture per book into Book_Cover (run once after the loader)
│   ├── gui.py              Part C: Streamlit GUI (entry point: sign-in, then the pages for the role)
│   ├── views_public.py     Sign in / Create account, and the Feature showcase
│   ├── views_member.py     Member pages: Home, Browse books (a page per book), My account
│   ├── views_staff.py      Librarian pages (Dashboard, Circulation, Members, Collection, Branch reports) and
│   │                       Admin pages (Overview, Reports, Review moderation, Data)
│   ├── ui.py               shared GUI helpers: database access, transactions, widgets, query panel
│   ├── auth.py             password hashing (salted PBKDF2-SHA256)
│   ├── static/             logo
│   ├── queries.py          the queries offered in the GUI (English titles + parameterized SQL)
│   ├── db.py, names.py     helpers
└── data/                   input data sets (see below); the large ones are downloaded, not kept in git
```

## 1. One-time setup (macOS)

MySQL 8 must be running. We use the MySQL Community Server installer for macOS (the `.dmg` from
https://dev.mysql.com/downloads/mysql/): start the server under **System Settings → MySQL → Start MySQL
Server**, or in a terminal with `sudo /usr/local/mysql/support-files/mysql.server start`. The installer puts
the `mysql` client in `/usr/local/mysql/bin`; to type just `mysql` in the commands below, run
`export PATH="/usr/local/mysql/bin:$PATH"` first (or use MySQL Workbench).

```bash
cd ShelfShare
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```

Copy `config.example.ini` to `config.ini` and put your MySQL user and password in it
(`cp config.example.ini config.ini`). `config.ini` is listed in `.gitignore`, so the password never goes to
GitHub. The settings can also come from the environment variables `SHELFSHARE_DB_HOST`, `SHELFSHARE_DB_PORT`,
`SHELFSHARE_DB_USER`, `SHELFSHARE_DB_PASSWORD` and `SHELFSHARE_DB_NAME`.

## 2. Data files

These small files are in the repository, so the data can be rebuilt exactly:

* `data/goodreads_books_kaggle.csv`: `books.csv` from
  https://www.kaggle.com/datasets/jealousleopard/goodreadsbooks, renamed (Kaggle needs a login).
* `data/openlibrary_publishers.csv`: the publishers that are not in the Kaggle file, looked up on Open
  Library by `python app/fetch_publishers.py` (about 2 minutes; only needed to refresh it).
* `data/chicago_libraries.csv`: the City of Chicago library list.
* `data/covers/lookup.csv`: which Open Library cover belongs to which book (see Cover pictures below).

The loader downloads the large files itself the first time: goodbooks-10k (`books.csv`, `ratings.csv`,
`to_read.csv`, about 85 MB) and goodbooks-10k-extended (`books_enriched.csv`).

## 3. Create the database (Part A)

In MySQL Workbench, open and run `sql/01_schema.sql`, or in a terminal:

```bash
mysql -u root -p < sql/01_schema.sql
```

## 4. Load the data (Part B)

```bash
python app/loader.py
```

This takes about 1–2 minutes. It inserts about 1.06 million reviews, 330K loans and 300K helpful votes,
then installs the triggers from `sql/02_triggers.sql`. It is meant to run once: if the tables already
have data it stops. To start over from an empty database: `python app/loader.py --reset`.

The generated loans, holds and fines are dated relative to the day of the load, and the random seed is
fixed. To get exactly the data used in the report and the class demo, load as if it were November 27, 2026:

```bash
python app/loader.py --reset --today 2026-11-27
```

Optional check: `mysql -u root -p < sql/03_checks.sql` — every rule should show 0 violations.

### Cover pictures

The book covers in goodbooks-10k are small (about 98×150 px) and a third of the books have none. To
store a sharper cover for each book in the `Book_Cover` table (source 5: the Open Library Books,
Search and Covers APIs), run once after the loader:

```bash
python app/fetch_covers.py
```

It takes about 30–60 minutes, because Open Library asks for about one search per second. It looks
up each book by ISBN, then by title and first author, downloads the large cover, scales it to at
most 400 px wide and stores it as a JPEG in `Book_Cover.image`. Books Open Library has no cover for
keep their Goodreads picture; books with no picture anywhere get a drawn cover in the GUI. It can be
stopped and started again: lookups and pictures are kept in `data/covers/` (the lookups are in the
repository, so a fresh copy only downloads the pictures, about 300 MB), so `loader.py --reset`
also puts them back without a new download, and `python app/fetch_covers.py --load-only` stores them
without the internet. If your database was built before `Book_Cover` existed, the script creates the
table itself, so you do not need to rebuild the database.

A few Open Library covers show another book or a blank page (the 400 most-reviewed books were
checked and fixed). If you see a wrong cover, find the book's `book_id`
(`SELECT book_id FROM Book WHERE title LIKE 'The Hobbit%'`) and look it up again by title and author:

```bash
python app/fetch_covers.py --redo 7 73
```

## 5. Start the GUI (Part C)

Start it from the project folder, so that the theme in `.streamlit/config.toml` is used:

```bash
streamlit run app/gui.py
```

The browser opens at http://localhost:8501 on the **Sign in** page.

| Who | Sign in with | Pages |
|---|---|---|
| Member | their email and a password. The 10,000 members created by the loader all have the password **123456**, for example `brenda.adams.17641@example.com` / 123456 | **Home** (their books on loan and on hold, with due dates and hold status; recommendations), **Browse books** (search and genre filter; a page per book with the copies on the shelf, place a hold, want-to-read, reviews, rate and review, mark a review as helpful), **My account** (loans with renewal, holds with cancel, fines, reviews, want-to-read list, change password) |
| Librarian | their staff email and the password `123456`; each of the 567 librarians works at their own branch, for example `robert.hicks.121@shelfshare.org` (Clearing). The short username `librarian` is Kyle Powell at Albany Park | **Dashboard** (overdue loans and the hold shelf of their branch), **Circulation** (check out; return, where a late return adds a fine and the copy is set aside for the next member waiting, and a copy can come back damaged or be recorded as lost with a fee; take fine payments), **Members** (find a member, register a new member), **Collection** (add copies of a book, which go to members waiting first; mark a copy damaged, lost or back in use), **Branch reports** (queries 3, 6, 8) |
| Admin | their staff email, or the username `admin`, and the password `123456` | **Overview** (key figures, checkouts per month), **Reports** (queries 4, 5, 6, 9, 10, 12), **Review moderation** (hide a review), **Data** (live record counts, constraints, triggers) |

New readers can make their own account under **Create account** on the sign-in page. Passwords are
stored only as salted PBKDF2-SHA256 hashes (`Member.password_hash`, `Staff.password_hash`).

The **Feature showcase** (top menu, also without signing in) walks through the Step 3 requirements:
all 12 queries with their SQL, a live count that changes when data changes, the list of inserts and
updates the pages make, buttons that try to break a rule (each runs in a transaction that is rolled
back), and facts read from `information_schema`.

Nothing is cached: every page and every **Run query** reads the current data from MySQL, and every
insert or update is checked by the table constraints and the triggers.

If you set up the database with an earlier version of these files, run steps 3 and 4 again
(`mysql -u root -p < sql/01_schema.sql`, then `python app/loader.py --reset`): the sign-in needs the new
`password_hash` and `username` columns. The generated data is the same as before.
