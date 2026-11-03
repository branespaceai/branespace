-- The actual physical lookup key owns settings invalidation, even for malformed rows.
CREATE TABLE settings_fact_state (
    coordinate_key RAW(32) NOT NULL PRIMARY KEY,
    revision NUMBER(19,0) NOT NULL CHECK (revision BETWEEN 0 AND 9223372036854775807)
)
/
INSERT INTO settings_fact_state SELECT coordinate_key,0 FROM settings
/
CREATE TRIGGER settings_fact_change BEFORE INSERT OR UPDATE OR DELETE ON settings FOR EACH ROW
BEGIN
    IF UPDATING OR DELETING THEN
        UPDATE settings_fact_state SET revision=revision+1 WHERE coordinate_key=:OLD.coordinate_key;
        IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20026, 'Settings fact state is unavailable'); END IF;
    END IF;
    IF INSERTING OR (UPDATING AND :OLD.coordinate_key<>:NEW.coordinate_key) THEN
        UPDATE settings_fact_state SET revision=revision+1 WHERE coordinate_key=:NEW.coordinate_key;
        IF SQL%ROWCOUNT=0 THEN
            -- A source collision is rejected by settings' physical primary key;
            -- Oracle rolls this head insertion back with that failed statement.
            INSERT INTO settings_fact_state VALUES (:NEW.coordinate_key,1);
        END IF;
    END IF;
END;
/
CREATE TRIGGER ORACLE_CHANGED_85CA0FE45359 BEFORE INSERT OR UPDATE OR DELETE ON SETTINGS_FACT_STATE BEGIN UPDATE oracle_storage_changes SET revision=revision+1 WHERE singleton=1; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20023, 'Core mutation clock is unavailable'); END IF; END;
/
