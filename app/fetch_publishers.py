"""
Looks up the publisher of each book's representative edition on the Open Library
Books API (source 4) for books that are not in the Kaggle Goodreads-books file.
Writes data/openlibrary_publishers.csv, which loader.py reads.  Run once, before the loader:

    python app/fetch_publishers.py
"""
import json
import os
import sys
import time
import urllib.parse
from pathlib import Path

import pandas as pd

from db import ROOT, https_open
from loader import FILES, isbn10_to_13, load_publishers, ensure_downloads

API = "https://openlibrary.org/api/books?format=json&jscmd=data&bibkeys="
OUT = FILES["openlibrary"]


def main():
    ensure_downloads()
    books = pd.read_csv(FILES["books"], dtype={"isbn": str})
    # keep only real strings: with pandas 3, .map() turns None into NaN, which is truthy
    isbns = [i for i in books["isbn"].map(isbn10_to_13) if isinstance(i, str)]
    known = load_publishers()
    done = {}
    if OUT.exists():
        prev = pd.read_csv(OUT, dtype=str)
        done = dict(zip(prev["isbn13"], prev["publisher"].fillna("")))
    todo = [i for i in isbns if i not in known and i not in done]
    print(f"{len(isbns)} valid ISBNs, {sum(1 for i in isbns if i in known)} matched in Kaggle, "
          f"{len(todo)} to look up on Open Library")
    for start in range(0, len(todo), 50):
        chunk = todo[start:start + 50]
        url = API + urllib.parse.quote(",".join("ISBN:" + i for i in chunk), safe=":,")
        for attempt in range(3):
            try:
                with https_open(url, timeout=60) as resp:
                    data = json.load(resp)
                break
            except Exception as exc:  # noqa: BLE001
                print("  retry:", exc)
                time.sleep(5 * (attempt + 1))
        else:
            sys.exit("Open Library is not reachable; run again later (finished lookups are kept).")
        for i in chunk:
            pubs = data.get("ISBN:" + i, {}).get("publishers", [])
            done[i] = pubs[0]["name"].strip() if pubs else ""
        pd.DataFrame(sorted(done.items()), columns=["isbn13", "publisher"]).to_csv(OUT, index=False)
        print(f"  {min(start + 50, len(todo))}/{len(todo)} looked up, "
              f"{sum(1 for v in done.values() if v)} publishers found so far")
        time.sleep(1)
    found = sum(1 for i in todo if done.get(i))
    print(f"Saved {OUT}: {found}/{len(todo)} looked-up ISBNs have a publisher; "
          f"{sum(1 for i in isbns if known.get(i) or done.get(i))}/{len(isbns)} books now have a publisher")


if __name__ == "__main__":
    main()
