-- G-06: one row for each attempt of a paid model call, in millionths of the currency.
-- used_micros stays NULL until the real usage is known; until then the reservation counts.
CREATE TABLE model_spend (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id       TEXT NOT NULL CHECK (tenant_id != ''),
    day             TEXT NOT NULL CHECK (day GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
    provider        TEXT NOT NULL,
    model_id        TEXT NOT NULL,
    currency        TEXT NOT NULL CHECK (currency != ''),
    reserved_micros INTEGER NOT NULL
        CHECK (typeof(reserved_micros) = 'integer' AND reserved_micros > 0),
    used_micros     INTEGER
        CHECK (used_micros IS NULL OR (typeof(used_micros) = 'integer' AND used_micros > 0)),
    reserved_at     TEXT NOT NULL,
    settled_at      TEXT
);
CREATE INDEX model_spend_day ON model_spend (day, tenant_id);
-- Nothing gives money back except the one settlement of an open reservation.
CREATE TRIGGER model_spend_settle_once BEFORE UPDATE ON model_spend
WHEN OLD.used_micros IS NOT NULL OR NEW.used_micros IS NULL
  OR NEW.id != OLD.id OR NEW.tenant_id != OLD.tenant_id OR NEW.day != OLD.day
  OR NEW.currency != OLD.currency OR NEW.reserved_micros != OLD.reserved_micros
BEGIN
    SELECT RAISE(ABORT, 'a reservation is settled once and not changed');
END;
CREATE TRIGGER model_spend_no_delete BEFORE DELETE ON model_spend BEGIN
    SELECT RAISE(ABORT, 'model_spend rows are not deleted');
END;
