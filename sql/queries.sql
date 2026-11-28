USE shelfshare;

-- Query 1: Books by an author, with their average rating
-- Lists every book written by authors whose name contains the text you enter, with the average rating from visible reviews, highest rated first.
SET @author = 'Tolkien';
SELECT a.name                     AS author,
       b.title                    AS title,
       b.pub_year                 AS year,
       ROUND(AVG(r.rating), 2)    AS avg_rating,
       COUNT(r.review_id)         AS num_ratings
FROM Author a
JOIN Writes w      ON w.author_id = a.author_id
JOIN Book b        ON b.book_id = w.book_id
LEFT JOIN Review r ON r.book_id = b.book_id AND r.hidden_by IS NULL   -- visible reviews only
WHERE a.name LIKE CONCAT('%', @author, '%')
GROUP BY a.author_id, a.name, b.book_id, b.title, b.pub_year
ORDER BY avg_rating DESC, num_ratings DESC;

-- Query 2: Where can I borrow a book right now?
-- For the chosen book, shows the branches that have a copy available to borrow and how many. A copy is available when it is in active condition, not on an open loan, and not reserved for a ready hold.
-- input 'Book': The Hobbit
SET @book_id = 7;
SELECT br.name                          AS branch,
       CONCAT(br.street, ', ', br.city) AS address,
       br.phone                         AS phone,
       COUNT(*)                         AS available_copies
FROM Copy c
JOIN Branch br ON br.branch_id = c.branch_id
WHERE c.book_id = @book_id
  AND c.condition_status = 'active'
  AND NOT EXISTS (SELECT 1 FROM Loan l
                   WHERE l.copy_id = c.copy_id AND l.return_date IS NULL)
  AND NOT EXISTS (SELECT 1 FROM Hold_Assignment ha
                    JOIN `Hold` h ON h.hold_id = ha.hold_id
                   WHERE ha.copy_id = c.copy_id AND h.status = 'ready')
GROUP BY br.branch_id, br.name, br.street, br.city, br.phone
ORDER BY available_copies DESC, branch;

-- Query 3: Overdue loans at a branch
-- Lists the loans of copies held at the chosen branch that are past their due date and not yet returned, most overdue first.
-- input 'Branch': Portage-Cragin
SET @branch_id = 58;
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
WHERE c.branch_id = @branch_id
  AND l.return_date IS NULL
  AND l.due_date < CURDATE()
ORDER BY days_overdue DESC, member;

-- Query 4: Top 10 most borrowed books in recent months
-- The ten books checked out most often in the last N months (6 by default), with their authors and genres.
SET @months = 6;
WITH recent AS (
    SELECT c.book_id, COUNT(*) AS times_borrowed
    FROM Loan l
    JOIN Copy c ON c.copy_id = l.copy_id
    WHERE l.checkout_date >= DATE_SUB(CURDATE(), INTERVAL @months MONTH)
    GROUP BY c.book_id
    ORDER BY times_borrowed DESC, c.book_id
    LIMIT 10
)
SELECT b.title          AS title,
       (SELECT GROUP_CONCAT(a.name ORDER BY w.author_order SEPARATOR ', ')
                 FROM Writes w JOIN Author a ON a.author_id = w.author_id
                WHERE w.book_id = b.book_id) AS authors,
       (SELECT GROUP_CONCAT(g.name ORDER BY g.name SEPARATOR ', ')
                FROM Classified_As ca JOIN Genre g ON g.genre_id = ca.genre_id
               WHERE ca.book_id = b.book_id) AS genres,
       r.times_borrowed AS times_borrowed
FROM recent r
JOIN Book b ON b.book_id = r.book_id
ORDER BY r.times_borrowed DESC, b.title;

-- Query 5: Genre summary: size, average rating and most borrowed book
-- For each genre: how many books it has, the average of all visible ratings of its books, and its most borrowed book of all time.
-- input 'Sort genres by': Number of books (most first)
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
ORDER BY num_books DESC;

-- Query 6: Members with unpaid fines
-- Members who owe at least the amount you enter in unpaid fines, the total they owe, and the books whose loans caused the fines.
SET @min_owed = 20;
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
HAVING total_owed >= @min_owed
ORDER BY total_owed DESC, member;

-- Query 7: Recommend books to a member
-- Recommends books from the genres of books the member rated 4 or 5 stars (visible reviews), excluding books the member already reviewed (including hidden reviews) or borrowed. Books that share more genres come first, then higher rated ones.
SET @member_id = 1;
-- input 'How many recommendations': 10
WITH liked_genres AS (
    SELECT DISTINCT ca.genre_id
    FROM Review r
    JOIN Classified_As ca ON ca.book_id = r.book_id
    WHERE r.member_id = @member_id AND r.hidden_by IS NULL AND r.rating >= 4
),
candidates AS (
    SELECT ca.book_id, COUNT(*) AS matching_genres
    FROM Classified_As ca
    JOIN liked_genres lg ON lg.genre_id = ca.genre_id
    WHERE NOT EXISTS (SELECT 1 FROM Review r
                       WHERE r.member_id = @member_id AND r.book_id = ca.book_id)
      AND NOT EXISTS (SELECT 1 FROM Loan l JOIN Copy c ON c.copy_id = l.copy_id
                       WHERE l.member_id = @member_id AND c.book_id = ca.book_id)
    GROUP BY ca.book_id
)
SELECT b.title                   AS title,
       (SELECT GROUP_CONCAT(a.name ORDER BY w.author_order SEPARATOR ', ')
                 FROM Writes w JOIN Author a ON a.author_id = w.author_id
                WHERE w.book_id = b.book_id) AS authors,
       cd.matching_genres        AS matching_genres,
       ROUND(AVG(r.rating), 2)   AS avg_rating,
       COUNT(r.review_id)        AS num_ratings
FROM candidates cd
JOIN Book b        ON b.book_id = cd.book_id
LEFT JOIN Review r ON r.book_id = b.book_id AND r.hidden_by IS NULL
GROUP BY b.book_id, b.title, cd.matching_genres
HAVING num_ratings >= 20
ORDER BY matching_genres DESC, avg_rating DESC
LIMIT 10;

-- Query 8: Hold queue for a book at a pickup branch
-- Shows the waiting holds for the chosen book at the chosen pickup branch, in the order they will be filled (by placement time, ties broken by hold ID).
-- input 'Book': The Hunger Games (The Hunger Games, #1)
SET @book_id = 1;
-- input 'Pickup branch': Garfield Ridge
SET @branch_id = 29;
SELECT ROW_NUMBER() OVER (ORDER BY h.placed_at, h.hold_id) AS queue_position,
       h.hold_id                                           AS hold_id,
       CONCAT(m.first_name, ' ', m.last_name)              AS member,
       h.placed_at                                         AS placed_at
FROM `Hold` h
JOIN Member m ON m.member_id = h.member_id
WHERE h.book_id = @book_id
  AND h.pickup_branch_id = @branch_id
  AND h.status = 'waiting'
ORDER BY h.placed_at, h.hold_id;

-- Query 9: Checkouts handled by each librarian in a month
-- Number of checkouts each librarian handled in the chosen month, grouped by branch (librarians do not move between branches).
SET @month = '2026-10-01';
SET @branch_id = NULL;
SELECT br.name                                AS branch,
       CONCAT(s.first_name, ' ', s.last_name) AS librarian,
       COUNT(l.loan_id)                       AS checkouts
FROM Librarian lb
JOIN Staff s       ON s.staff_id = lb.staff_id
JOIN Branch br     ON br.branch_id = lb.branch_id
LEFT JOIN Loan l   ON l.librarian_id = lb.staff_id
                  AND l.checkout_date >= @month
                  AND l.checkout_date <  DATE_ADD(@month, INTERVAL 1 MONTH)
WHERE (@branch_id IS NULL OR br.branch_id = @branch_id)
GROUP BY br.branch_id, br.name, lb.staff_id, s.first_name, s.last_name
ORDER BY branch, checkouts DESC, librarian;

-- Query 10: Popular to-read books with few copies
-- Books that at least N members have on their want-to-read lists but that have fewer than K active copies, so the library may want to buy more.
SET @min_members = 50;
SET @max_copies = 2;
SELECT b.title                         AS title,
       (SELECT GROUP_CONCAT(a.name ORDER BY w.author_order SEPARATOR ', ')
                 FROM Writes w JOIN Author a ON a.author_id = w.author_id
                WHERE w.book_id = b.book_id) AS authors,
       w.members                       AS members_want_to_read,
       COALESCE(c.active_copies, 0)    AS active_copies
FROM (SELECT book_id, COUNT(*) AS members
        FROM Wants_To_Read GROUP BY book_id
      HAVING COUNT(*) >= @min_members) w
JOIN Book b ON b.book_id = w.book_id
LEFT JOIN (SELECT book_id, COUNT(*) AS active_copies
             FROM Copy WHERE condition_status = 'active'
            GROUP BY book_id) c ON c.book_id = w.book_id
WHERE COALESCE(c.active_copies, 0) < @max_copies
ORDER BY members_want_to_read DESC, title;

-- Query 11: Most helpful reviews of a book
-- The visible reviews of the chosen book that the most members marked as helpful, with the reviewer's name and rating.
-- input 'Book': The Hobbit
SET @book_id = 7;
-- input 'How many reviews': 5
SELECT CONCAT(m.first_name, ' ', m.last_name) AS reviewer,
       r.rating                               AS rating,
       r.review_date                          AS review_date,
       r.review_text                          AS review,
       COUNT(f.member_id)                     AS helpful_votes
FROM Review r
JOIN Member m             ON m.member_id = r.member_id
LEFT JOIN Finds_Helpful f ON f.review_id = r.review_id
WHERE r.book_id = @book_id
  AND r.hidden_by IS NULL
  AND r.review_text IS NOT NULL
GROUP BY r.review_id, m.first_name, m.last_name, r.rating, r.review_date, r.review_text
ORDER BY helpful_votes DESC, r.review_date DESC
LIMIT 5;

-- Query 12: Members who reviewed a book without borrowing it
-- Members who reviewed the chosen book but never borrowed any copy of it from the library.
-- input 'Book': The Hobbit
SET @book_id = 7;
SELECT m.member_id                            AS member_id,
       CONCAT(m.first_name, ' ', m.last_name) AS member,
       r.rating                               AS rating,
       r.review_date                          AS review_date
FROM Review r
JOIN Member m ON m.member_id = r.member_id
WHERE r.book_id = @book_id
  AND NOT EXISTS (SELECT 1
                    FROM Loan l JOIN Copy c ON c.copy_id = l.copy_id
                   WHERE l.member_id = r.member_id AND c.book_id = r.book_id)
ORDER BY r.review_date DESC, member;
