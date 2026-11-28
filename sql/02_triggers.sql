-- =====================================================================
-- ShelfShare: business rules that span several tables (R8, R13, R15, R19)
-- These cannot be written as CHECK or FOREIGN KEY constraints, so they are
-- enforced with triggers. The loader creates them AFTER the bulk load
-- (the generator already respects every rule), so every later insert made
-- through the GUI or the MySQL shell is checked.
-- =====================================================================
USE shelfshare;

DROP TRIGGER IF EXISTS trg_librarian_disjoint;
DROP TRIGGER IF EXISTS trg_admin_disjoint;
DROP TRIGGER IF EXISTS trg_loan_rules;
DROP TRIGGER IF EXISTS trg_hold_assignment_rules;
DROP TRIGGER IF EXISTS trg_helpful_not_own;

DELIMITER $$

-- R8: Staff specialization is disjoint (a staff member is a Librarian OR an Admin).
CREATE TRIGGER trg_librarian_disjoint BEFORE INSERT ON Librarian
FOR EACH ROW
BEGIN
    IF EXISTS (SELECT 1 FROM Admin WHERE staff_id = NEW.staff_id) THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'This staff member is already an admin.';
    END IF;
END$$

CREATE TRIGGER trg_admin_disjoint BEFORE INSERT ON Admin
FOR EACH ROW
BEGIN
    IF EXISTS (SELECT 1 FROM Librarian WHERE staff_id = NEW.staff_id) THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'This staff member is already a librarian.';
    END IF;
END$$

-- R13 / R15: rules checked when a copy is checked out.
CREATE TRIGGER trg_loan_rules BEFORE INSERT ON Loan
FOR EACH ROW
BEGIN
    DECLARE v_copy_branch INT;
    DECLARE v_condition   VARCHAR(10);
    DECLARE v_lib_branch  INT;
    DECLARE v_open        INT;
    DECLARE v_max         INT;

    SELECT branch_id, condition_status INTO v_copy_branch, v_condition
      FROM Copy WHERE copy_id = NEW.copy_id;
    SELECT branch_id INTO v_lib_branch
      FROM Librarian WHERE staff_id = NEW.librarian_id;

    IF v_condition <> 'active' THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'This copy is damaged or lost and cannot be borrowed.';
    END IF;

    -- A librarian can only check out copies at their own branch.
    IF v_lib_branch <> v_copy_branch THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'The librarian does not work at the branch that holds this copy.';
    END IF;

    -- A copy can be on at most one open loan.
    IF EXISTS (SELECT 1 FROM Loan WHERE copy_id = NEW.copy_id AND return_date IS NULL) THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'This copy is already on an open loan.';
    END IF;

    -- A copy reserved for another member's ready hold cannot be lent.
    IF EXISTS (SELECT 1 FROM Hold_Assignment ha JOIN `Hold` h ON h.hold_id = ha.hold_id
                WHERE ha.copy_id = NEW.copy_id AND h.status = 'ready'
                  AND h.member_id <> NEW.member_id) THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'This copy is reserved for another member''s hold.';
    END IF;

    -- A member cannot exceed the loan limit of their membership type.
    SELECT mt.max_loans INTO v_max
      FROM Member m JOIN Membership_Type mt ON mt.type_id = m.type_id
     WHERE m.member_id = NEW.member_id;
    SELECT COUNT(*) INTO v_open
      FROM Loan WHERE member_id = NEW.member_id AND return_date IS NULL;
    IF v_open >= v_max THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'The member has reached the loan limit of their membership type.';
    END IF;
END$$

-- R15: a ready hold gets one copy of the held book at the pickup branch that is
-- active, not on an open loan, and not assigned to another ready hold.
CREATE TRIGGER trg_hold_assignment_rules BEFORE INSERT ON Hold_Assignment
FOR EACH ROW
BEGIN
    DECLARE v_status VARCHAR(10);
    DECLARE v_book INT;
    DECLARE v_branch INT;

    SELECT status, book_id, pickup_branch_id INTO v_status, v_book, v_branch
      FROM `Hold` WHERE hold_id = NEW.hold_id;

    IF v_status <> 'ready' THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Only a ready hold can be assigned a copy.';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM Copy WHERE copy_id = NEW.copy_id AND book_id = v_book
                      AND branch_id = v_branch AND condition_status = 'active') THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'The copy must be an active copy of the held book at the pickup branch.';
    END IF;
    IF EXISTS (SELECT 1 FROM Loan WHERE copy_id = NEW.copy_id AND return_date IS NULL) THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'The copy is on an open loan.';
    END IF;
    IF EXISTS (SELECT 1 FROM Hold_Assignment ha JOIN `Hold` h ON h.hold_id = ha.hold_id
                WHERE ha.copy_id = NEW.copy_id AND h.status = 'ready') THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'The copy is already assigned to another ready hold.';
    END IF;
END$$

-- R19 (constraint 10): a member cannot mark their own review as helpful.
CREATE TRIGGER trg_helpful_not_own BEFORE INSERT ON Finds_Helpful
FOR EACH ROW
BEGIN
    IF EXISTS (SELECT 1 FROM Review WHERE review_id = NEW.review_id AND member_id = NEW.member_id) THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'A member cannot mark their own review as helpful.';
    END IF;
END$$

DELIMITER ;
