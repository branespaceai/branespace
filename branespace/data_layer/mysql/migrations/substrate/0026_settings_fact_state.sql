-- Physical settings coordinates own private transactional heads, including deletion tombstones.
CREATE TABLE settings_fact_state (
    coordinate_key BINARY(32) NOT NULL PRIMARY KEY,
    revision BIGINT NOT NULL CHECK (revision>=0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin
/
INSERT INTO settings_fact_state SELECT coordinate_key,0 FROM settings
/
CREATE TRIGGER settings_fact_insert BEFORE INSERT ON settings FOR EACH ROW
BEGIN
    IF NOT EXISTS (SELECT 1 FROM settings_fact_state WHERE coordinate_key=NEW.coordinate_key)
       AND EXISTS (SELECT 1 FROM settings WHERE coordinate_key=NEW.coordinate_key) THEN
        SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20026, MESSAGE_TEXT='Settings fact revision is unavailable';
    END IF;
    INSERT INTO settings_fact_state VALUES (NEW.coordinate_key,1)
    ON DUPLICATE KEY UPDATE revision=revision+1;
END
/
CREATE TRIGGER settings_fact_update BEFORE UPDATE ON settings FOR EACH ROW
BEGIN
    UPDATE settings_fact_state SET revision=revision+1 WHERE coordinate_key=OLD.coordinate_key;
    IF ROW_COUNT()<>1 THEN
        SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20026, MESSAGE_TEXT='Settings fact revision is unavailable';
    END IF;
    IF NEW.coordinate_key<>OLD.coordinate_key THEN
        IF NOT EXISTS (SELECT 1 FROM settings_fact_state WHERE coordinate_key=NEW.coordinate_key)
           AND EXISTS (SELECT 1 FROM settings WHERE coordinate_key=NEW.coordinate_key) THEN
            SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20026, MESSAGE_TEXT='Settings fact revision is unavailable';
        END IF;
        INSERT INTO settings_fact_state VALUES (NEW.coordinate_key,1)
        ON DUPLICATE KEY UPDATE revision=revision+1;
    END IF;
END
/
CREATE TRIGGER settings_fact_delete BEFORE DELETE ON settings FOR EACH ROW
BEGIN
    UPDATE settings_fact_state SET revision=revision+1 WHERE coordinate_key=OLD.coordinate_key;
    IF ROW_COUNT()<>1 THEN
        SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20026, MESSAGE_TEXT='Settings fact revision is unavailable';
    END IF;
END
/
CREATE TRIGGER mysql_changed_76e57d48dcc8f9f2 BEFORE INSERT ON settings_fact_state FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_6d5152f8d6393037 BEFORE UPDATE ON settings_fact_state FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
CREATE TRIGGER mysql_changed_78771571cb5cad5d BEFORE DELETE ON settings_fact_state FOR EACH ROW BEGIN UPDATE mysql_storage_changes SET revision=revision+1 WHERE singleton=1; IF ROW_COUNT()<>1 THEN SIGNAL SQLSTATE '45000' SET MYSQL_ERRNO=20023,MESSAGE_TEXT='Core mutation clock is unavailable'; END IF; SET @branespace_mutation_count=COALESCE(@branespace_mutation_count,0)+1; END
/
