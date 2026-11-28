"""
Finds a sharp cover picture for every book and stores it in the Book_Cover table.

Source 5, Open Library (https://openlibrary.org/dev/docs/api/covers):
  1. the Books API, 50 ISBNs per request, gives the cover of the book's own edition;
  2. for books it does not know, the Search API, by title and first author, gives the cover of
     another edition of the same work;
  3. the cover is downloaded in Open Library's large size.
Books that Open Library has no cover for keep the Goodreads picture from goodbooks-10k
(Book.cover_url) when there is one. Every picture is scaled to at most 400 px wide and stored as
JPEG. Books with no picture at all get a drawn cover in the app.

Run it once, after loader.py, from the project folder:

    python app/fetch_covers.py              # look up, download and store (about 30-60 minutes)
    python app/fetch_covers.py --limit 30   # try it on the first 30 books only
    python app/fetch_covers.py --load-only  # store the pictures already downloaded (no internet)
    python app/fetch_covers.py --redo 7 42  # a cover is wrong: look these books up again by title

It can be stopped and started again: lookups are kept in data/covers/lookup.csv and pictures in
data/covers/<book_id>.jpg, so a second run only does what is left. loader.py --reset also stores
the downloaded pictures again, so a rebuilt database does not need a new download.
"""
import argparse
import csv
import io
import json
import re
import sys
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from PIL import Image

from db import ROOT, connect, https_open

COVERS = Path(ROOT) / "data" / "covers"
LOOKUP = COVERS / "lookup.csv"
SCHEMA = Path(ROOT) / "sql" / "01_schema.sql"
BOOKS_API = "https://openlibrary.org/api/books?format=json&jscmd=data&bibkeys="
SEARCH_API = "https://openlibrary.org/search.json?limit=1&fields=cover_i&"
COVER_URL = "https://covers.openlibrary.org/b/id/{}-L.jpg"
MAX_WIDTH = 400
# Open Library pictures narrower than this are blank placeholders, not covers. Goodreads pictures
# are kept down to 60 px (goodbooks-10k links its 98 px size): a small real cover beats none.
MIN_WIDTH = {"openlibrary": 120, "goodreads": 60}
FIELDS = ["book_id", "source", "source_url", "status"]


def log(msg):
    print(f"[{datetime.now():%H:%M:%S}] {msg}", flush=True)


def get(url, timeout=60, tries=3):
    """The body of url, or None for 404. Retries on network errors and on Open Library being busy."""
    for attempt in range(tries):
        try:
            with https_open(url, timeout=timeout) as resp:
                return resp.read()
        except Exception as exc:  # noqa: BLE001
            if getattr(exc, "code", None) == 404:
                return None
            if attempt == tries - 1:
                raise
            time.sleep(5 * (attempt + 1))


def create_table(conn):
    """Creates Book_Cover from its definition in 01_schema.sql, if the database does not have it yet
    (a database built before covers were added), so the whole database need not be rebuilt."""
    ddl = re.search(r"CREATE TABLE Book_Cover \([\s\S]*?\);", SCHEMA.read_text()).group(0)
    cur = conn.cursor()
    cur.execute(ddl.replace("CREATE TABLE", "CREATE TABLE IF NOT EXISTS", 1).rstrip(";"))
    cur.close()


def read_lookup():
    if not LOOKUP.exists():
        return {}
    with LOOKUP.open(newline="", encoding="utf-8") as f:
        return {int(r["book_id"]): r for r in csv.DictReader(f)}


def write_lookup(done):
    tmp = LOOKUP.with_suffix(".tmp")
    with tmp.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        for k in sorted(done):
            w.writerow({f: done[k].get(f, "") for f in FIELDS})
    tmp.replace(LOOKUP)


def by_isbn(books, done):
    """Open Library Books API, 50 ISBNs per request."""
    todo = [b for b in books if b["book_id"] not in done]
    log(f"Step 1 of 3: looking up {len(todo):,} ISBNs on Open Library ...")
    for start in range(0, len(todo), 50):
        chunk = todo[start:start + 50]
        url = BOOKS_API + ",".join("ISBN:" + b["isbn13"] for b in chunk)
        data = json.loads(get(url) or b"{}")
        for b in chunk:
            cover = data.get("ISBN:" + b["isbn13"], {}).get("cover", {})
            big = cover.get("large") or cover.get("medium")
            done[b["book_id"]] = ({"book_id": b["book_id"], "source": "openlibrary", "source_url": big,
                                   "status": "found"} if big else
                                  {"book_id": b["book_id"], "status": "no_isbn_match"})
        write_lookup(done)
        if (start // 50) % 10 == 9 or start + 50 >= len(todo):
            found = sum(1 for d in done.values() if d["status"] == "found")
            log(f"  {min(start + 50, len(todo)):,}/{len(todo):,} looked up, {found:,} covers found so far")
        time.sleep(1)


def by_title(books, done):
    """Open Library Search API by title and first author, one book per second."""
    todo = [b for b in books if done.get(b["book_id"], {}).get("status") == "no_isbn_match"]
    log(f"Step 2 of 3: searching {len(todo):,} books by title and author (about one per second) ...")
    for n, b in enumerate(todo, 1):
        title = re.sub(r"\s*\([^()]*#[^()]*\)$", "", b["title"])      # drop "(Series, #2)"
        q = urllib.parse.urlencode({"title": title, "author": b["author"] or ""})
        try:
            docs = json.loads(get(SEARCH_API + q) or b"{}").get("docs", [])
        except Exception as exc:  # noqa: BLE001
            log(f"  search failed for book {b['book_id']} ({exc}); it will be tried again next run")
            continue
        cid = docs[0].get("cover_i") if docs else None
        if cid and COVER_URL.format(cid) == b.get("wrong_url"):
            cid = None                                   # the same picture that was reported as wrong
        done[b["book_id"]] = ({"book_id": b["book_id"], "source": "openlibrary",
                               "source_url": COVER_URL.format(cid), "status": "found"} if cid else
                              {"book_id": b["book_id"], "status": "not_on_openlibrary"})
        if n % 50 == 0 or n == len(todo):
            write_lookup(done)
            found = sum(1 for d in done.values() if d["status"] == "found")
            log(f"  {n:,}/{len(todo):,} searched, {found:,} covers found so far")
        time.sleep(1)


def shrink(raw, source):
    """JPEG bytes of the picture, at most MAX_WIDTH wide, or None if it is too small to be a cover."""
    im = Image.open(io.BytesIO(raw))
    if im.width < MIN_WIDTH[source] or im.height < MIN_WIDTH[source]:
        return None
    im = im.convert("RGB")
    if im.width > MAX_WIDTH:
        im = im.resize((MAX_WIDTH, round(im.height * MAX_WIDTH / im.width)), Image.LANCZOS)
    out = io.BytesIO()
    im.save(out, "JPEG", quality=84, optimize=True, progressive=True)
    return out.getvalue()


def goodreads_urls(url):
    """The Goodreads picture in a larger size first ('l' instead of 'm'), then as given."""
    if not url or "nophoto" in url:
        return []
    big = re.sub(r"(/books/\d+)m(/\d+\.jpg)$", r"\1l\2", url)
    return [big, url] if big != url else [url]


def download(b, entry):
    """Downloads one cover into data/covers/<book_id>.jpg. Returns the updated lookup entry."""
    path = COVERS / f"{b['book_id']}.jpg"
    tries = ([(entry["source_url"], "openlibrary")] if entry.get("status") == "found" else [])
    tries += [(u, "goodreads") for u in goodreads_urls(b["cover_url"]) if u != b.get("wrong_url")]
    for url, source in tries:
        try:
            raw = get(url, timeout=60, tries=2)
            jpg = shrink(raw, source) if raw else None
        except Exception:  # noqa: BLE001
            jpg = None
        if jpg:
            path.write_bytes(jpg)
            return {"book_id": b["book_id"], "source": source, "source_url": url, "status": "downloaded"}
    return {"book_id": b["book_id"], "status": "no_cover"}


def download_all(books, done, workers):
    # books still waiting for a title search (it failed last time) are left for the next run
    todo = [b for b in books if done.get(b["book_id"], {}).get("status") in ("found", "not_on_openlibrary")]
    log(f"Step 3 of 3: downloading {len(todo):,} covers ...")
    with ThreadPoolExecutor(workers) as pool:
        for n, entry in enumerate(pool.map(lambda b: download(b, done.get(b["book_id"], {})), todo), 1):
            done[entry["book_id"]] = entry
            if n % 200 == 0 or n == len(todo):
                write_lookup(done)
                got = sum(1 for d in done.values() if d["status"] == "downloaded")
                log(f"  {n:,}/{len(todo):,} done, {got:,} pictures saved so far")


def store(conn, done):
    """Inserts (or replaces) every downloaded picture in Book_Cover, 200 rows per statement."""
    create_table(conn)
    cur = conn.cursor()
    cur.execute("SELECT book_id FROM Book")
    in_db = {r[0] for r in cur.fetchall()}
    rows = []
    for book_id, d in sorted(done.items()):
        path = COVERS / f"{book_id}.jpg"
        if d["status"] != "downloaded" or book_id not in in_db or not path.exists():
            continue
        data = path.read_bytes()
        w, h = Image.open(io.BytesIO(data)).size
        rows.append((book_id, data, "image/jpeg", w, h, d["source"], d["source_url"][:255], datetime.now()))
    sql = ("INSERT INTO Book_Cover (book_id, image, mime_type, width, height, source, source_url, fetched_at) "
           "VALUES (%s, %s, %s, %s, %s, %s, %s, %s) AS new ON DUPLICATE KEY UPDATE image = new.image, "
           "width = new.width, height = new.height, source = new.source, source_url = new.source_url, "
           "fetched_at = new.fetched_at")
    for start in range(0, len(rows), 200):
        cur.executemany(sql, rows[start:start + 200])
        conn.commit()
    # a book whose cover was redone and has no picture any more loses its old (wrong) one
    gone = [k for k, d in done.items() if d["status"] == "no_cover" and k in in_db]
    if gone:
        cur.execute(f"DELETE FROM Book_Cover WHERE book_id IN ({', '.join(['%s'] * len(gone))})", gone)
        conn.commit()
    cur.close()
    return len(rows)


def load_cached(conn):
    """Used by loader.py: stores the pictures already in data/covers, if any. Returns how many."""
    done = read_lookup()
    return store(conn, done) if done else 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--limit", type=int, help="only the first N books (to try it out)")
    ap.add_argument("--load-only", action="store_true", help="store the downloaded pictures, no internet")
    ap.add_argument("--workers", type=int, default=6, help="parallel picture downloads (default 6)")
    ap.add_argument("--redo", type=int, nargs="+", metavar="BOOK_ID",
                    help="these books have a wrong cover: look them up again by title and author, "
                         "skipping the wrong picture, and replace it")
    args = ap.parse_args()
    COVERS.mkdir(parents=True, exist_ok=True)
    conn = connect()
    done = read_lookup()
    if not args.load_only:
        cur = conn.cursor(dictionary=True)
        cur.execute("""SELECT b.book_id, b.isbn13, b.title, b.cover_url,
                              (SELECT a.name FROM Writes w JOIN Author a ON a.author_id = w.author_id
                               WHERE w.book_id = b.book_id ORDER BY w.author_order LIMIT 1) AS author
                       FROM Book b ORDER BY b.book_id""")
        books = cur.fetchall()
        cur.close()
        if args.limit:
            books = books[:args.limit]
        if args.redo:
            books = [b for b in books if b["book_id"] in set(args.redo)]
            for b in books:
                b["wrong_url"] = done.get(b["book_id"], {}).get("source_url")
                done[b["book_id"]] = {"book_id": b["book_id"], "status": "no_isbn_match"}
        try:
            by_isbn(books, done)
            by_title(books, done)
            download_all(books, done, args.workers)
        except KeyboardInterrupt:
            write_lookup(done)
            sys.exit("Stopped. Run the same command again to continue where it left off.")
        except Exception as exc:  # noqa: BLE001
            write_lookup(done)
            sys.exit(f"Open Library is not reachable right now ({exc}). Run again later; "
                     "finished lookups and downloads are kept.")
    n = store(conn, done)
    conn.close()
    sources = {}
    for d in done.values():
        if d["status"] == "downloaded":
            sources[d["source"]] = sources.get(d["source"], 0) + 1
    missing = sum(1 for d in done.values() if d["status"] == "no_cover")
    log(f"Stored {n:,} covers in Book_Cover ({', '.join(f'{v:,} from {k}' for k, v in sources.items()) or 'none'}); "
        f"{missing:,} books have no cover anywhere and get a drawn cover in the app.")


if __name__ == "__main__":
    main()
