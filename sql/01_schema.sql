-- Step 3 / Part A: database and tables
-- Run in MySQL Workbench or:  mysql -u root -p < sql/01_schema.sql

DROP DATABASE IF EXISTS shelfshare;
CREATE DATABASE shelfshare CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
USE shelfshare;


CREATE TABLE Author (
    author_id    INT           NOT NULL AUTO_INCREMENT,
    name         VARCHAR(100)  NOT NULL,
    PRIMARY KEY (author_id),
    INDEX idx_author_name (name)
);

CREATE TABLE Publisher (
    publisher_id INT           NOT NULL AUTO_INCREMENT,
    name         VARCHAR(150)  NOT NULL,
    PRIMARY KEY (publisher_id),
    INDEX idx_publisher_name (name)
);

CREATE TABLE Genre (
    genre_id     INT           NOT NULL AUTO_INCREMENT,
    name         VARCHAR(50)   NOT NULL,
    PRIMARY KEY (genre_id),
    UNIQUE KEY uq_genre_name (name)
);

CREATE TABLE Book (
    book_id      INT           NOT NULL AUTO_INCREMENT,
    isbn13       CHAR(13)      NOT NULL,
    title        VARCHAR(255)  NOT NULL,
    pub_year     SMALLINT      NOT NULL,          -- SMALLINT, not YEAR: some works are BCE (negative years)
    language     VARCHAR(10)   NOT NULL,
    cover_url    VARCHAR(255)  NOT NULL,
    publisher_id INT           NOT NULL,
    PRIMARY KEY (book_id),
    UNIQUE KEY uq_book_isbn13 (isbn13),
    INDEX idx_book_title (title),
    CONSTRAINT fk_book_publisher FOREIGN KEY (publisher_id) REFERENCES Publisher (publisher_id),
    CONSTRAINT ck_book_isbn13 CHECK (isbn13 REGEXP '^97[89][0-9]{10}$'),
    CONSTRAINT ck_book_pub_year CHECK (pub_year <= 2100)
);

-- One cover picture per book (0..1), stored in the database itself. Filled by app/fetch_covers.py
-- from Open Library (or, when Open Library has none, the Goodreads picture in Book.cover_url);
-- the picture is scaled to at most 400 px wide and kept as JPEG.
CREATE TABLE Book_Cover (
    book_id      INT                NOT NULL,
    image        MEDIUMBLOB         NOT NULL,
    mime_type    VARCHAR(20)        NOT NULL DEFAULT 'image/jpeg',
    width        SMALLINT UNSIGNED  NOT NULL,
    height       SMALLINT UNSIGNED  NOT NULL,
    source       VARCHAR(20)        NOT NULL,
    source_url   VARCHAR(255)       NOT NULL,
    fetched_at   DATETIME           NOT NULL,
    PRIMARY KEY (book_id),
    CONSTRAINT fk_cover_book FOREIGN KEY (book_id) REFERENCES Book (book_id) ON DELETE CASCADE,
    CONSTRAINT ck_cover_source CHECK (source IN ('openlibrary', 'goodreads')),
    CONSTRAINT ck_cover_size CHECK (width BETWEEN 1 AND 400 AND height > 0)
);

CREATE TABLE Writes (
    book_id      INT       NOT NULL,
    author_id    INT       NOT NULL,
    author_order TINYINT   NOT NULL,
    PRIMARY KEY (book_id, author_id),
    UNIQUE KEY uq_writes_order (book_id, author_order),
    INDEX idx_writes_author (author_id),
    CONSTRAINT fk_writes_book   FOREIGN KEY (book_id)   REFERENCES Book (book_id)     ON DELETE CASCADE,
    CONSTRAINT fk_writes_author FOREIGN KEY (author_id) REFERENCES Author (author_id),
    CONSTRAINT ck_writes_order CHECK (author_order > 0)
);

CREATE TABLE Classified_As (
    book_id   INT NOT NULL,
    genre_id  INT NOT NULL,
    PRIMARY KEY (book_id, genre_id),
    INDEX idx_class_genre (genre_id),
    CONSTRAINT fk_class_book  FOREIGN KEY (book_id)  REFERENCES Book (book_id)   ON DELETE CASCADE,
    CONSTRAINT fk_class_genre FOREIGN KEY (genre_id) REFERENCES Genre (genre_id)
);

CREATE TABLE Branch (
    branch_id    INT           NOT NULL AUTO_INCREMENT,
    name         VARCHAR(100)  NOT NULL,
    street       VARCHAR(150)  NOT NULL,
    city         VARCHAR(60)   NOT NULL,
    state        CHAR(2)       NOT NULL,
    zip          CHAR(5)       NOT NULL,
    phone        VARCHAR(20)   NOT NULL,
    manager_id   INT           NULL,               -- set NOT NULL after the initial load
    PRIMARY KEY (branch_id),
    UNIQUE KEY uq_branch_manager (manager_id),     -- a librarian manages at most one branch
    CONSTRAINT ck_branch_zip CHECK (zip REGEXP '^[0-9]{5}$')
);

CREATE TABLE Branch_Hours (
    branch_id    INT       NOT NULL,
    day_of_week  TINYINT   NOT NULL,               -- 1 = Monday ... 7 = Sunday
    open_time    TIME      NULL,
    close_time   TIME      NULL,                   -- both NULL = closed that day
    PRIMARY KEY (branch_id, day_of_week),
    CONSTRAINT fk_hours_branch FOREIGN KEY (branch_id) REFERENCES Branch (branch_id) ON DELETE CASCADE,
    CONSTRAINT ck_hours_day CHECK (day_of_week BETWEEN 1 AND 7),
    CONSTRAINT ck_hours_times CHECK (
        (open_time IS NULL AND close_time IS NULL) OR
        (open_time IS NOT NULL AND close_time IS NOT NULL AND open_time < close_time))
);

CREATE TABLE Staff (
    staff_id     INT           NOT NULL AUTO_INCREMENT,
    first_name   VARCHAR(50)   NOT NULL,
    last_name    VARCHAR(50)   NOT NULL,
    email        VARCHAR(120)  NOT NULL,
    phone        VARCHAR(20)   NOT NULL,
    hire_date    DATE          NOT NULL,
    username     VARCHAR(30)   NULL,               -- sign-in name; only staff with a GUI account have one
    password_hash VARCHAR(255) NULL,               -- salted PBKDF2-SHA256 hash, never the password itself
    PRIMARY KEY (staff_id),
    UNIQUE KEY uq_staff_email (email),
    UNIQUE KEY uq_staff_username (username),
    CONSTRAINT ck_staff_email CHECK (email LIKE '%_@_%._%'),
    CONSTRAINT ck_staff_account CHECK ((username IS NULL AND password_hash IS NULL) OR
                                       (username IS NOT NULL AND password_hash IS NOT NULL))
);

CREATE TABLE Librarian (
    staff_id     INT NOT NULL,
    branch_id    INT NOT NULL,
    PRIMARY KEY (staff_id),
    UNIQUE KEY uq_librarian_staff_branch (staff_id, branch_id),   -- target of Branch's manager FK
    INDEX idx_librarian_branch (branch_id),
    CONSTRAINT fk_librarian_staff  FOREIGN KEY (staff_id)  REFERENCES Staff (staff_id) ON DELETE CASCADE,
    CONSTRAINT fk_librarian_branch FOREIGN KEY (branch_id) REFERENCES Branch (branch_id)
);

CREATE TABLE Admin (
    staff_id     INT NOT NULL,
    PRIMARY KEY (staff_id),
    CONSTRAINT fk_admin_staff FOREIGN KEY (staff_id) REFERENCES Staff (staff_id) ON DELETE CASCADE
);

-- The manager must be a librarian who works at the branch he or she manages:
-- (manager_id, branch_id) must exist as a (staff_id, branch_id) pair in Librarian.
ALTER TABLE Branch
    ADD CONSTRAINT fk_branch_manager
    FOREIGN KEY (manager_id, branch_id) REFERENCES Librarian (staff_id, branch_id);

CREATE TABLE Membership_Type (
    type_id      INT           NOT NULL AUTO_INCREMENT,
    type_name    VARCHAR(30)   NOT NULL,
    max_loans    TINYINT       NOT NULL,
    loan_days    SMALLINT      NOT NULL,
    daily_fee    DECIMAL(5,2)  NOT NULL,
    PRIMARY KEY (type_id),
    UNIQUE KEY uq_type_name (type_name),
    CONSTRAINT ck_type_values CHECK (max_loans > 0 AND loan_days > 0 AND daily_fee >= 0)
);

CREATE TABLE Member (
    member_id       INT           NOT NULL AUTO_INCREMENT,
    first_name      VARCHAR(50)   NOT NULL,
    last_name       VARCHAR(50)   NOT NULL,
    email           VARCHAR(120)  NOT NULL,
    phone           VARCHAR(20)   NOT NULL,
    join_date       DATE          NOT NULL DEFAULT (CURRENT_DATE),
    home_branch_id  INT           NOT NULL,
    type_id         INT           NOT NULL,
    password_hash   VARCHAR(255)  NOT NULL,         -- salted PBKDF2-SHA256 hash; members sign in with their email
    PRIMARY KEY (member_id),
    UNIQUE KEY uq_member_email (email),
    INDEX idx_member_name (last_name, first_name),
    CONSTRAINT fk_member_branch FOREIGN KEY (home_branch_id) REFERENCES Branch (branch_id),
    CONSTRAINT fk_member_type   FOREIGN KEY (type_id)        REFERENCES Membership_Type (type_id),
    CONSTRAINT ck_member_email CHECK (email LIKE '%_@_%._%')
);

CREATE TABLE Copy (
    copy_id          INT          NOT NULL AUTO_INCREMENT,
    barcode          CHAR(12)     NOT NULL,
    book_id          INT          NOT NULL,
    branch_id        INT          NOT NULL,
    acquired_date    DATE         NOT NULL,
    condition_status ENUM('active','damaged','lost') NOT NULL DEFAULT 'active',
    PRIMARY KEY (copy_id),
    UNIQUE KEY uq_copy_barcode (barcode),
    INDEX idx_copy_book_branch (book_id, branch_id),
    INDEX idx_copy_branch (branch_id),
    CONSTRAINT fk_copy_book   FOREIGN KEY (book_id)   REFERENCES Book (book_id),
    CONSTRAINT fk_copy_branch FOREIGN KEY (branch_id) REFERENCES Branch (branch_id)
);

CREATE TABLE Loan (
    loan_id        INT   NOT NULL AUTO_INCREMENT,
    copy_id        INT   NOT NULL,
    member_id      INT   NOT NULL,
    librarian_id   INT   NOT NULL,
    checkout_date  DATE  NOT NULL DEFAULT (CURRENT_DATE),
    due_date       DATE  NOT NULL,
    return_date    DATE  NULL,                      -- NULL while the loan is open
    PRIMARY KEY (loan_id),
    INDEX idx_loan_copy_return (copy_id, return_date),
    INDEX idx_loan_member_return (member_id, return_date),
    INDEX idx_loan_librarian_date (librarian_id, checkout_date),
    INDEX idx_loan_checkout (checkout_date),
    CONSTRAINT fk_loan_copy      FOREIGN KEY (copy_id)      REFERENCES Copy (copy_id),
    CONSTRAINT fk_loan_member    FOREIGN KEY (member_id)    REFERENCES Member (member_id),
    CONSTRAINT fk_loan_librarian FOREIGN KEY (librarian_id) REFERENCES Librarian (staff_id),
    CONSTRAINT ck_loan_dates CHECK (due_date > checkout_date AND
                                    (return_date IS NULL OR return_date >= checkout_date))
);

CREATE TABLE Fine (
    loan_id      INT           NOT NULL,
    fine_number  TINYINT       NOT NULL,            -- partial key within the loan
    amount       DECIMAL(7,2)  NOT NULL,
    reason       ENUM('late','damaged','lost') NOT NULL,
    issued_date  DATE          NOT NULL,
    paid_date    DATE          NULL,                -- NULL = unpaid
    PRIMARY KEY (loan_id, fine_number),
    INDEX idx_fine_unpaid (paid_date),
    CONSTRAINT fk_fine_loan FOREIGN KEY (loan_id) REFERENCES Loan (loan_id) ON DELETE CASCADE,
    CONSTRAINT ck_fine_values CHECK (amount > 0 AND fine_number > 0 AND
                                     (paid_date IS NULL OR paid_date >= issued_date))
);

CREATE TABLE `Hold` (                               -- HOLD is a MySQL keyword-like name; always quote it
    hold_id           INT       NOT NULL AUTO_INCREMENT,
    member_id         INT       NOT NULL,
    book_id           INT       NOT NULL,
    pickup_branch_id  INT       NOT NULL,
    placed_at         DATETIME  NOT NULL DEFAULT CURRENT_TIMESTAMP,
    status            ENUM('waiting','ready','picked_up','cancelled','expired') NOT NULL DEFAULT 'waiting',
    PRIMARY KEY (hold_id),
    INDEX idx_hold_queue (book_id, pickup_branch_id, status, placed_at),
    INDEX idx_hold_member (member_id),
    CONSTRAINT fk_hold_member FOREIGN KEY (member_id)        REFERENCES Member (member_id),
    CONSTRAINT fk_hold_book   FOREIGN KEY (book_id)          REFERENCES Book (book_id),
    CONSTRAINT fk_hold_branch FOREIGN KEY (pickup_branch_id) REFERENCES Branch (branch_id)
);

CREATE TABLE Hold_Assignment (
    hold_id   INT NOT NULL,
    copy_id   INT NOT NULL,
    PRIMARY KEY (hold_id),
    INDEX idx_assign_copy (copy_id),
    CONSTRAINT fk_assign_hold FOREIGN KEY (hold_id) REFERENCES `Hold` (hold_id) ON DELETE CASCADE,
    CONSTRAINT fk_assign_copy FOREIGN KEY (copy_id) REFERENCES Copy (copy_id)
);

CREATE TABLE Review (
    review_id    INT       NOT NULL AUTO_INCREMENT,
    member_id    INT       NOT NULL,
    book_id      INT       NOT NULL,
    rating       TINYINT   NOT NULL,
    review_text  TEXT      NULL,
    review_date  DATE      NOT NULL DEFAULT (CURRENT_DATE),
    hidden_by    INT       NULL,                    -- the admin who hid it
    hidden_date  DATE      NULL,
    PRIMARY KEY (review_id),
    UNIQUE KEY uq_review_member_book (member_id, book_id),
    INDEX idx_review_book (book_id, hidden_by, rating),
    CONSTRAINT fk_review_member FOREIGN KEY (member_id) REFERENCES Member (member_id),
    CONSTRAINT fk_review_book   FOREIGN KEY (book_id)   REFERENCES Book (book_id),
    CONSTRAINT fk_review_admin  FOREIGN KEY (hidden_by) REFERENCES Admin (staff_id),
    CONSTRAINT ck_review_rating CHECK (rating BETWEEN 1 AND 5),
    CONSTRAINT ck_review_hidden CHECK ((hidden_by IS NULL AND hidden_date IS NULL) OR
                                       (hidden_by IS NOT NULL AND hidden_date IS NOT NULL AND
                                        hidden_date >= review_date))
);

CREATE TABLE Finds_Helpful (
    member_id    INT   NOT NULL,
    review_id    INT   NOT NULL,
    marked_date  DATE  NOT NULL DEFAULT (CURRENT_DATE),
    PRIMARY KEY (member_id, review_id),
    INDEX idx_helpful_review (review_id),
    CONSTRAINT fk_helpful_member FOREIGN KEY (member_id) REFERENCES Member (member_id),
    CONSTRAINT fk_helpful_review FOREIGN KEY (review_id) REFERENCES Review (review_id) ON DELETE CASCADE
);

CREATE TABLE Wants_To_Read (
    member_id    INT   NOT NULL,
    book_id      INT   NOT NULL,
    added_date   DATE  NOT NULL DEFAULT (CURRENT_DATE),
    PRIMARY KEY (member_id, book_id),
    INDEX idx_wtr_book (book_id),
    CONSTRAINT fk_wtr_member FOREIGN KEY (member_id) REFERENCES Member (member_id),
    CONSTRAINT fk_wtr_book   FOREIGN KEY (book_id)   REFERENCES Book (book_id)
);
