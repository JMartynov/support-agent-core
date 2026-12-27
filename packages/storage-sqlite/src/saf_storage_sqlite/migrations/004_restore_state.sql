-- G-09: is this database an older copy? last_write is also in a file next to the database; after a
-- restore the two differ. restored_at is the time when that was noticed last.
CREATE TABLE restore_state (
    id          INTEGER PRIMARY KEY CHECK (id = 1),
    last_write  TEXT,
    restored_at TEXT
);
INSERT INTO restore_state (id) VALUES (1);
CREATE TRIGGER restore_state_no_delete BEFORE DELETE ON restore_state BEGIN
    SELECT RAISE(ABORT, 'the restore state is not deleted');
END;
