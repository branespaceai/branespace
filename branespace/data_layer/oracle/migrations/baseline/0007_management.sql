-- Operator-owned lifecycle metadata. Empty history denotes an unprovisioned
-- managed profile; creating tables alone never enrolls a personal namespace.
CREATE TABLE managed_namespace_history (
    revision NUMBER(19) GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    store_id VARCHAR2(36 BYTE) NOT NULL,
    history_id VARCHAR2(36 BYTE) NOT NULL,
    generation NUMBER(19) NOT NULL CHECK (generation>=0),
    phase VARCHAR2(9 BYTE) NOT NULL CHECK (phase IN ('ready','draining','migrating','recovery')),
    schema_checksum VARCHAR2(64 BYTE) NOT NULL
)
/
CREATE TABLE managed_migration_steps (
    revision NUMBER(19) GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    step_id CLOB NOT NULL,
    checksum VARCHAR2(64 BYTE) NOT NULL,
    outcome VARCHAR2(7 BYTE) NOT NULL CHECK (outcome IN ('started','applied'))
)
/
CREATE TRIGGER managed_history_immutable BEFORE UPDATE OR DELETE ON managed_namespace_history
BEGIN
    RAISE_APPLICATION_ERROR(-20033,'Managed namespace history is append only');
END;
/
CREATE TRIGGER managed_steps_immutable BEFORE UPDATE OR DELETE ON managed_migration_steps
BEGIN
    RAISE_APPLICATION_ERROR(-20033,'Managed migration history is append only');
END;
/
