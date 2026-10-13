-- Oracle-only, non-canonical mutation clock. Runtime roles may read, never write it.
CREATE TABLE oracle_storage_changes (
    singleton NUMBER(1) PRIMARY KEY CHECK (singleton=1),
    revision NUMBER(38) NOT NULL CHECK (revision>=0)
) ROWDEPENDENCIES
/
INSERT INTO oracle_storage_changes(singleton,revision) VALUES (1,0)
/
