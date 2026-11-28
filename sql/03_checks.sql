-- Sanity checks for the loaded data. Every query should return 0.
USE shelfshare;
SELECT 'copies with more than one open loan' AS rule_check, COUNT(*) AS violations FROM
  (SELECT copy_id FROM Loan WHERE return_date IS NULL GROUP BY copy_id HAVING COUNT(*) > 1) x
UNION ALL
-- Dates have no time of day, so a copy returned in the morning may be lent again the same day:
-- two loans overlap only if each one starts before the other one ends.
SELECT 'overlapping loans of the same copy', COUNT(*) FROM Loan a JOIN Loan b
  ON a.copy_id = b.copy_id AND a.loan_id < b.loan_id
 AND b.checkout_date < COALESCE(a.return_date, '9999-12-31')
 AND a.checkout_date < COALESCE(b.return_date, '9999-12-31')
UNION ALL
SELECT 'members over their open-loan limit', COUNT(*) FROM
  (SELECT l.member_id FROM Loan l JOIN Member m ON m.member_id = l.member_id
     JOIN Membership_Type t ON t.type_id = m.type_id
    WHERE l.return_date IS NULL GROUP BY l.member_id, t.max_loans HAVING COUNT(*) > t.max_loans) x
UNION ALL
SELECT 'loans by a librarian of another branch', COUNT(*) FROM Loan l
  JOIN Copy c ON c.copy_id = l.copy_id JOIN Librarian lb ON lb.staff_id = l.librarian_id
 WHERE lb.branch_id <> c.branch_id
UNION ALL
SELECT 'manager not working at the managed branch', COUNT(*) FROM Branch b
  JOIN Librarian l ON l.staff_id = b.manager_id WHERE l.branch_id <> b.branch_id
UNION ALL
SELECT 'ready holds without exactly one valid copy', COUNT(*) FROM `Hold` h
  LEFT JOIN Hold_Assignment ha ON ha.hold_id = h.hold_id
  LEFT JOIN Copy c ON c.copy_id = ha.copy_id
 WHERE h.status = 'ready' AND (c.copy_id IS NULL OR c.book_id <> h.book_id
       OR c.branch_id <> h.pickup_branch_id OR c.condition_status <> 'active'
       OR EXISTS (SELECT 1 FROM Loan l WHERE l.copy_id = c.copy_id AND l.return_date IS NULL))
UNION ALL
SELECT 'waiting holds with an assigned copy', COUNT(*) FROM `Hold` h
  JOIN Hold_Assignment ha ON ha.hold_id = h.hold_id WHERE h.status = 'waiting'
UNION ALL
SELECT 'copies assigned to more than one ready hold', COUNT(*) FROM
  (SELECT ha.copy_id FROM Hold_Assignment ha JOIN `Hold` h ON h.hold_id = ha.hold_id
    WHERE h.status = 'ready' GROUP BY ha.copy_id HAVING COUNT(*) > 1) x
UNION ALL
SELECT 'members marking their own review helpful', COUNT(*) FROM Finds_Helpful f
  JOIN Review r ON r.review_id = f.review_id WHERE r.member_id = f.member_id
UNION ALL
SELECT 'staff that are both librarian and admin', COUNT(*) FROM Librarian l JOIN Admin a USING (staff_id)
UNION ALL
SELECT 'staff that are neither librarian nor admin', COUNT(*) FROM Staff s
 WHERE s.staff_id NOT IN (SELECT staff_id FROM Librarian) AND s.staff_id NOT IN (SELECT staff_id FROM Admin)
UNION ALL
SELECT 'branches without exactly 7 hour rows', COUNT(*) FROM
  (SELECT b.branch_id FROM Branch b LEFT JOIN Branch_Hours h ON h.branch_id = b.branch_id
    GROUP BY b.branch_id HAVING COUNT(h.day_of_week) <> 7) x
UNION ALL
SELECT 'loans before the member joined or the copy was acquired', COUNT(*) FROM Loan l
  JOIN Member m ON m.member_id = l.member_id JOIN Copy c ON c.copy_id = l.copy_id
 WHERE l.checkout_date < m.join_date OR l.checkout_date < c.acquired_date
UNION ALL
SELECT 'loans checked out by staff hired later', COUNT(*) FROM Loan l
  JOIN Staff s ON s.staff_id = l.librarian_id WHERE l.checkout_date < s.hire_date
UNION ALL
SELECT 'dates in the future', (SELECT COUNT(*) FROM Loan WHERE checkout_date > CURDATE() OR return_date > CURDATE())
  + (SELECT COUNT(*) FROM Review WHERE review_date > CURDATE())
  + (SELECT COUNT(*) FROM Fine WHERE paid_date > CURDATE())
UNION ALL
SELECT 'to-read entries for books the member already rated', COUNT(*) FROM Wants_To_Read w
  JOIN Review r ON r.member_id = w.member_id AND r.book_id = w.book_id;
