-- Native MySQL schema; slash-only lines delimit statements.
CREATE TABLE mysql_storage_changes (
    singleton TINYINT PRIMARY KEY CHECK (singleton=1),
    revision BIGINT NOT NULL CHECK (revision>=0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
INSERT INTO mysql_storage_changes(singleton,revision) VALUES (1,0)
/
