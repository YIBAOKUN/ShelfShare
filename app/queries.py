"""
The queries ShelfShare supports. Each query has an English title for the user,
the inputs it asks for, and a parameterized SQL statement (users never type SQL).

Input kinds understood by the GUI:
  text    free text (used with LIKE)
  int     whole number (min/max/default)
  book    a book picked from a searchable list (value = book_id)
  branch  a branch picked from a list (value = branch_id)
  member  a member id (the GUI shows the member's name)
  month   a month picked from a list (value = first day of the month, 'YYYY-MM-01')
  choice  one of a fixed list of options; the SQL fragment comes from a whitelist
'default_sql' gives a default that is looked up in the database, so that the
first run of each query shows a meaningful result.
"""

AUTHORS_OF = """(SELECT GROUP_CONCAT(a.name ORDER BY w.author_order SEPARATOR ', ')
                 FROM Writes w JOIN Author a ON a.author_id = w.author_id
                WHERE w.book_id = b.book_id)"""
GENRES_OF = """(SELECT GROUP_CONCAT(g.name ORDER BY g.name SEPARATOR ', ')
                FROM Classified_As ca JOIN Genre g ON g.genre_id = ca.genre_id
               WHERE ca.book_id = b.book_id)"""

QUERIES = [
    {
        "id": 1,
        "title": "Books by an author, with their average rating",
        "description": "Lists every book written by authors whose name contains the text you enter, "
                       "with the average rating from visible reviews, highest rated first.",
        "params": [{"name": "author", "label": "Author name (or part of it)", "kind": "text",
                    "default": "Tolkien"}],
        "sql": """
SELECT a.name                     AS author,
       b.title                    AS title,
       b.pub_year                 AS year,
       ROUND(AVG(r.rating), 2)    AS avg_rating,
       COUNT(r.review_id)         AS num_ratings
FROM Author a
JOIN Writes w      ON w.author_id = a.author_id
JOIN Book b        ON b.book_id = w.book_id
LEFT JOIN Review r ON r.book_id = b.book_id AND r.hidden_by IS NULL   -- visible reviews only
WHERE a.name LIKE CONCAT('%', %(author)s, '%')
GROUP BY a.author_id, a.name, b.book_id, b.title, b.pub_year
ORDER BY avg_rating DESC, num_ratings DESC;""",
    },
    {
        "id": 2,
        "title": "Where can I borrow a book right now?",
        "description": "For the chosen book, shows the branches that have a copy available to borrow and how many. "
                       "A copy is available when it is in active condition, not on an open loan, and not "
                       "reserved for a ready hold.",
        "params": [{"name": "book_id", "label": "Book", "kind": "book",
                    "default_sql": "SELECT book_id FROM Book WHERE title LIKE 'The Hobbit%' ORDER BY book_id LIMIT 1"}],
        "sql": """
SELECT br.name                          AS branch,
       CONCAT(br.street, ', ', br.city) AS address,
       br.phone                         AS phone,
       COUNT(*)                         AS available_copies
FROM Copy c
JOIN Branch br ON br.branch_id = c.branch_id
WHERE c.book_id = %(book_id)s
  AND c.condition_status = 'active'
  AND NOT EXISTS (SELECT 1 FROM Loan l
                   WHERE l.copy_id = c.copy_id AND l.return_date IS NULL)
  AND NOT EXISTS (SELECT 1 FROM Hold_Assignment ha
                    JOIN `Hold` h ON h.hold_id = ha.hold_id
                   WHERE ha.copy_id = c.copy_id AND h.status = 'ready')
GROUP BY br.branch_id, br.name, br.street, br.city, br.phone
ORDER BY available_copies DESC, branch;""",
    },
    {
        "id": 3,
        "title": "Overdue loans at a branch",
        "description": "Lists the loans of copies held at the chosen branch that are past their due date "
                       "and not yet returned, most overdue first.",
        "params": [{"name": "branch_id", "label": "Branch", "kind": "branch",
                    "default_sql": """SELECT c.branch_id FROM Loan l JOIN Copy c ON c.copy_id = l.copy_id
                                      WHERE l.return_date IS NULL AND l.due_date < CURDATE()
                                      GROUP BY c.branch_id ORDER BY COUNT(*) DESC LIMIT 1"""}],
        "sql": """
SELECT l.loan_id                              AS loan_id,
       CONCAT(m.first_name, ' ', m.last_name) AS member,
       m.phone                                AS member_phone,
       b.title                                AS title,
       c.barcode                              AS barcode,
       l.checkout_date                        AS checkout_date,
       l.due_date                             AS due_date,
       DATEDIFF(CURDATE(), l.due_date)        AS days_overdue
FROM Loan l
JOIN Copy c   ON c.copy_id = l.copy_id
JOIN Member m ON m.member_id = l.member_id
JOIN Book b   ON b.book_id = c.book_id
WHERE c.branch_id = %(branch_id)s
  AND l.return_date IS NULL
  AND l.due_date < CURDATE()
ORDER BY days_overdue DESC, member;""",
    },
    {
        "id": 4,
        "title": "Top 10 most borrowed books in recent months",
        "description": "The ten books checked out most often in the last N months (6 by default), "
                       "with their authors and genres.",
        "params": [{"name": "months", "label": "Number of recent months", "kind": "int",
                    "default": 6, "min": 1, "max": 60}],
        "sql": """
WITH recent AS (
    SELECT c.book_id, COUNT(*) AS times_borrowed
    FROM Loan l
    JOIN Copy c ON c.copy_id = l.copy_id
    WHERE l.checkout_date >= DATE_SUB(CURDATE(), INTERVAL %(months)s MONTH)
    GROUP BY c.book_id
    ORDER BY times_borrowed DESC, c.book_id
    LIMIT 10
)
SELECT b.title          AS title,
       """ + AUTHORS_OF + """ AS authors,
       """ + GENRES_OF + """ AS genres,
       r.times_borrowed AS times_borrowed
FROM recent r
JOIN Book b ON b.book_id = r.book_id
ORDER BY r.times_borrowed DESC, b.title;""",
    },
    {
        "id": 5,
        "title": "Genre summary: size, average rating and most borrowed book",
        "description": "For each genre: how many books it has, the average of all visible ratings of its books, "
                       "and its most borrowed book of all time.",
        "params": [{"name": "order", "label": "Sort genres by", "kind": "choice",
                    "options": {"Genre name": "genre ASC",
                                "Number of books (most first)": "num_books DESC",
                                "Average rating (highest first)": "avg_rating DESC"},
                    "default": "Number of books (most first)"}],
        "sql": """
WITH genre_size AS (
    SELECT genre_id, COUNT(*) AS num_books
    FROM Classified_As GROUP BY genre_id
),
book_rating AS (                       -- visible ratings per book
    SELECT book_id, SUM(rating) AS rating_sum, COUNT(*) AS rating_count
    FROM Review WHERE hidden_by IS NULL
    GROUP BY book_id
),
genre_rating AS (                      -- average of all visible ratings in the genre
    SELECT ca.genre_id, SUM(br.rating_sum) / SUM(br.rating_count) AS avg_rating
    FROM Classified_As ca
    JOIN book_rating br ON br.book_id = ca.book_id
    GROUP BY ca.genre_id
),
book_loans AS (
    SELECT c.book_id, COUNT(*) AS loans
    FROM Loan l JOIN Copy c ON c.copy_id = l.copy_id
    GROUP BY c.book_id
),
ranked AS (
    SELECT ca.genre_id, bl.book_id, bl.loans,
           ROW_NUMBER() OVER (PARTITION BY ca.genre_id ORDER BY bl.loans DESC, bl.book_id) AS rn
    FROM Classified_As ca
    JOIN book_loans bl ON bl.book_id = ca.book_id
)
SELECT g.name                     AS genre,
       gs.num_books               AS num_books,
       ROUND(gr.avg_rating, 2)    AS avg_rating,
       b.title                    AS most_borrowed_book,
       rk.loans                   AS times_borrowed
FROM Genre g
JOIN genre_size gs        ON gs.genre_id = g.genre_id
LEFT JOIN genre_rating gr ON gr.genre_id = g.genre_id
LEFT JOIN ranked rk       ON rk.genre_id = g.genre_id AND rk.rn = 1
LEFT JOIN Book b          ON b.book_id = rk.book_id
ORDER BY {order};""",
    },
    {
        "id": 6,
        "title": "Members with unpaid fines",
        "description": "Members who owe at least the amount you enter in unpaid fines, the total they owe, "
                       "and the books whose loans caused the fines.",
        "params": [{"name": "min_owed", "label": "Minimum total owed ($)", "kind": "int",
                    "default": 20, "min": 0, "max": 1000}],
        "sql": """
SELECT m.member_id                                   AS member_id,
       CONCAT(m.first_name, ' ', m.last_name)        AS member,
       m.email                                       AS email,
       COUNT(*)                                      AS unpaid_fines,
       SUM(f.amount)                                 AS total_owed,
       GROUP_CONCAT(DISTINCT b.title ORDER BY b.title SEPARATOR '; ') AS books
FROM Fine f
JOIN Loan l   ON l.loan_id = f.loan_id
JOIN Member m ON m.member_id = l.member_id
JOIN Copy c   ON c.copy_id = l.copy_id
JOIN Book b   ON b.book_id = c.book_id
WHERE f.paid_date IS NULL
GROUP BY m.member_id, m.first_name, m.last_name, m.email
HAVING total_owed >= %(min_owed)s
ORDER BY total_owed DESC, member;""",
    },
    {
        "id": 7,
        "title": "Recommend books to a member",
        "description": "Recommends books from the genres of books the member rated 4 or 5 stars (visible reviews), "
                       "excluding books the member already reviewed (including hidden reviews) or borrowed. "
                       "Books that share more genres come first, then higher rated ones.",
        "params": [{"name": "member_id", "label": "Member ID", "kind": "member",
                    "default_sql": "SELECT MIN(member_id) FROM Member"},
                   {"name": "limit", "label": "How many recommendations", "kind": "int",
                    "default": 10, "min": 1, "max": 50}],
        "sql": """
WITH liked_genres AS (
    SELECT DISTINCT ca.genre_id
    FROM Review r
    JOIN Classified_As ca ON ca.book_id = r.book_id
    WHERE r.member_id = %(member_id)s AND r.hidden_by IS NULL AND r.rating >= 4
),
candidates AS (
    SELECT ca.book_id, COUNT(*) AS matching_genres
    FROM Classified_As ca
    JOIN liked_genres lg ON lg.genre_id = ca.genre_id
    WHERE NOT EXISTS (SELECT 1 FROM Review r
                       WHERE r.member_id = %(member_id)s AND r.book_id = ca.book_id)
      AND NOT EXISTS (SELECT 1 FROM Loan l JOIN Copy c ON c.copy_id = l.copy_id
                       WHERE l.member_id = %(member_id)s AND c.book_id = ca.book_id)
    GROUP BY ca.book_id
)
SELECT b.title                   AS title,
       """ + AUTHORS_OF + """ AS authors,
       cd.matching_genres        AS matching_genres,
       ROUND(AVG(r.rating), 2)   AS avg_rating,
       COUNT(r.review_id)        AS num_ratings
FROM candidates cd
JOIN Book b        ON b.book_id = cd.book_id
LEFT JOIN Review r ON r.book_id = b.book_id AND r.hidden_by IS NULL
GROUP BY b.book_id, b.title, cd.matching_genres
HAVING num_ratings >= 20
ORDER BY matching_genres DESC, avg_rating DESC
LIMIT %(limit)s;""",
    },
    {
        "id": 8,
        "title": "Hold queue for a book at a pickup branch",
        "description": "Shows the waiting holds for the chosen book at the chosen pickup branch, in the order "
                       "they will be filled (by placement time, ties broken by hold ID).",
        "params": [{"name": "book_id", "label": "Book", "kind": "book",
                    "default_sql": """SELECT book_id FROM `Hold` WHERE status = 'waiting'
                                      GROUP BY book_id, pickup_branch_id ORDER BY COUNT(*) DESC, book_id LIMIT 1"""},
                   {"name": "branch_id", "label": "Pickup branch", "kind": "branch",
                    "default_sql": """SELECT pickup_branch_id FROM `Hold` WHERE status = 'waiting'
                                      GROUP BY book_id, pickup_branch_id ORDER BY COUNT(*) DESC, book_id LIMIT 1"""}],
        "sql": """
SELECT ROW_NUMBER() OVER (ORDER BY h.placed_at, h.hold_id) AS queue_position,
       h.hold_id                                           AS hold_id,
       CONCAT(m.first_name, ' ', m.last_name)              AS member,
       h.placed_at                                         AS placed_at
FROM `Hold` h
JOIN Member m ON m.member_id = h.member_id
WHERE h.book_id = %(book_id)s
  AND h.pickup_branch_id = %(branch_id)s
  AND h.status = 'waiting'
ORDER BY h.placed_at, h.hold_id;""",
    },
    {
        "id": 9,
        "title": "Checkouts handled by each librarian in a month",
        "description": "Number of checkouts each librarian handled in the chosen month, grouped by branch "
                       "(librarians do not move between branches).",
        "params": [{"name": "month", "label": "Month", "kind": "month"},
                   {"name": "branch_id", "label": "Branch (optional)", "kind": "branch", "optional": True}],
        "sql": """
SELECT br.name                                AS branch,
       CONCAT(s.first_name, ' ', s.last_name) AS librarian,
       COUNT(l.loan_id)                       AS checkouts
FROM Librarian lb
JOIN Staff s       ON s.staff_id = lb.staff_id
JOIN Branch br     ON br.branch_id = lb.branch_id
LEFT JOIN Loan l   ON l.librarian_id = lb.staff_id
                  AND l.checkout_date >= %(month)s
                  AND l.checkout_date <  DATE_ADD(%(month)s, INTERVAL 1 MONTH)
WHERE (%(branch_id)s IS NULL OR br.branch_id = %(branch_id)s)
GROUP BY br.branch_id, br.name, lb.staff_id, s.first_name, s.last_name
ORDER BY branch, checkouts DESC, librarian;""",
    },
    {
        "id": 10,
        "title": "Popular to-read books with few copies",
        "description": "Books that at least N members have on their want-to-read lists but that have fewer than "
                       "K active copies, so the library may want to buy more.",
        "params": [{"name": "min_members", "label": "At least this many members want to read it", "kind": "int",
                    "default": 50, "min": 1, "max": 5000},
                   {"name": "max_copies", "label": "Fewer than this many active copies", "kind": "int",
                    "default": 2, "min": 1, "max": 50}],
        "sql": """
SELECT b.title                         AS title,
       """ + AUTHORS_OF + """ AS authors,
       w.members                       AS members_want_to_read,
       COALESCE(c.active_copies, 0)    AS active_copies
FROM (SELECT book_id, COUNT(*) AS members
        FROM Wants_To_Read GROUP BY book_id
      HAVING COUNT(*) >= %(min_members)s) w
JOIN Book b ON b.book_id = w.book_id
LEFT JOIN (SELECT book_id, COUNT(*) AS active_copies
             FROM Copy WHERE condition_status = 'active'
            GROUP BY book_id) c ON c.book_id = w.book_id
WHERE COALESCE(c.active_copies, 0) < %(max_copies)s
ORDER BY members_want_to_read DESC, title;""",
    },
    {
        "id": 11,
        "title": "Most helpful reviews of a book",
        "description": "The visible reviews of the chosen book that the most members marked as helpful, "
                       "with the reviewer's name and rating.",
        "params": [{"name": "book_id", "label": "Book", "kind": "book",
                    "default_sql": "SELECT book_id FROM Book WHERE title LIKE 'The Hobbit%' ORDER BY book_id LIMIT 1"},
                   {"name": "limit", "label": "How many reviews", "kind": "int", "default": 5, "min": 1, "max": 50}],
        "sql": """
SELECT CONCAT(m.first_name, ' ', m.last_name) AS reviewer,
       r.rating                               AS rating,
       r.review_date                          AS review_date,
       r.review_text                          AS review,
       COUNT(f.member_id)                     AS helpful_votes
FROM Review r
JOIN Member m             ON m.member_id = r.member_id
LEFT JOIN Finds_Helpful f ON f.review_id = r.review_id
WHERE r.book_id = %(book_id)s
  AND r.hidden_by IS NULL
  AND r.review_text IS NOT NULL
GROUP BY r.review_id, m.first_name, m.last_name, r.rating, r.review_date, r.review_text
ORDER BY helpful_votes DESC, r.review_date DESC
LIMIT %(limit)s;""",
    },
    {
        "id": 12,
        "title": "Members who reviewed a book without borrowing it",
        "description": "Members who reviewed the chosen book but never borrowed any copy of it from the library.",
        "params": [{"name": "book_id", "label": "Book", "kind": "book",
                    "default_sql": "SELECT book_id FROM Book WHERE title LIKE 'The Hobbit%' ORDER BY book_id LIMIT 1"}],
        "sql": """
SELECT m.member_id                            AS member_id,
       CONCAT(m.first_name, ' ', m.last_name) AS member,
       r.rating                               AS rating,
       r.review_date                          AS review_date
FROM Review r
JOIN Member m ON m.member_id = r.member_id
WHERE r.book_id = %(book_id)s
  AND NOT EXISTS (SELECT 1
                    FROM Loan l JOIN Copy c ON c.copy_id = l.copy_id
                   WHERE l.member_id = r.member_id AND c.book_id = r.book_id)
ORDER BY r.review_date DESC, member;""",
    },
]


def build_sql(query, values):
    """Returns (sql, params) ready for cursor.execute. 'choice' inputs are substituted from a whitelist."""
    sql = query["sql"].strip()
    params = {}
    for p in query["params"]:
        v = values.get(p["name"])
        if p["kind"] == "choice":
            sql = sql.replace("{" + p["name"] + "}", p["options"][v])
        else:
            params[p["name"]] = v
    # mysql-connector uses %(name)s placeholders, so literal % signs must be doubled.
    sql = sql.replace("'%'", "'%%'")
    return sql, params
