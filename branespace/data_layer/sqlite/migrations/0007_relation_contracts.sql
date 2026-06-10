ALTER TABLE relations
ADD COLUMN weight REAL NOT NULL DEFAULT 1.0 CHECK (weight >= 0.0);

ALTER TABLE relations
ADD COLUMN schema_version INTEGER NOT NULL DEFAULT 1 CHECK (schema_version > 0);

CREATE TABLE relation_participants_new (
    relation_id TEXT NOT NULL,
    position INTEGER NOT NULL CHECK (position > 0),
    role TEXT NOT NULL,
    target_type TEXT NOT NULL,
    target_id TEXT NOT NULL,
    PRIMARY KEY (relation_id, position),
    UNIQUE (relation_id, target_type, target_id),
    FOREIGN KEY (relation_id) REFERENCES relations(id) ON DELETE CASCADE
);

INSERT INTO relation_participants_new (relation_id, position, role, target_type, target_id)
SELECT relation_id, position, role, 'brane', brane_id
FROM relation_participants;

DROP TABLE relation_participants;

ALTER TABLE relation_participants_new
RENAME TO relation_participants;

CREATE INDEX relation_participants_target_idx
ON relation_participants (target_type, target_id, relation_id);

CREATE TRIGGER relation_participants_brane_insert_guard
BEFORE INSERT ON relation_participants
WHEN NEW.target_type = 'brane'
    AND NOT EXISTS (SELECT 1 FROM branes WHERE id = NEW.target_id)
BEGIN
    SELECT RAISE(ABORT, 'brane relation participant target not found');
END;

CREATE TRIGGER relation_participants_brane_update_guard
BEFORE UPDATE OF target_type, target_id ON relation_participants
WHEN NEW.target_type = 'brane'
    AND NOT EXISTS (SELECT 1 FROM branes WHERE id = NEW.target_id)
BEGIN
    SELECT RAISE(ABORT, 'brane relation participant target not found');
END;

CREATE TRIGGER branes_relation_participants_delete_guard
BEFORE DELETE ON branes
WHEN EXISTS (
    SELECT 1
    FROM relation_participants
    WHERE target_type = 'brane'
        AND target_id = OLD.id
)
BEGIN
    SELECT RAISE(ABORT, 'brane is referenced by relation participant');
END;
