CREATE TABLE sqlserver_storage_changes (
    singleton TINYINT PRIMARY KEY NONCLUSTERED CHECK (singleton=1),
    revision BIGINT NOT NULL CHECK (revision>=0)
)
/
INSERT INTO sqlserver_storage_changes(singleton,revision) VALUES (1,0)
/
