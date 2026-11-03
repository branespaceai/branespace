-- Derived physical-coordinate heads; settings events remain canonical truth.
CREATE TABLE settings_fact_state (
    scope_type TEXT COLLATE BINARY NOT NULL CHECK (typeof(scope_type) = 'text'),
    scope_id TEXT COLLATE BINARY NOT NULL CHECK (typeof(scope_id) = 'text'),
    setting_key TEXT COLLATE BINARY NOT NULL CHECK (typeof(setting_key) = 'text'),
    revision INTEGER NOT NULL CHECK (
        typeof(revision) = 'integer' AND revision BETWEEN 0 AND 9223372036854775807
    ),
    PRIMARY KEY (scope_type, scope_id, setting_key)
);
INSERT INTO settings_fact_state (scope_type, scope_id, setting_key, revision)
SELECT scope_type, scope_id, key, 0 FROM settings;

CREATE TRIGGER settings_fact_insert BEFORE INSERT ON settings
BEGIN
    SELECT CASE WHEN EXISTS (
        SELECT 1 FROM settings s
        WHERE s.scope_type = NEW.scope_type AND s.scope_id = NEW.scope_id AND s.key = NEW.key
    ) AND NOT EXISTS (
        SELECT 1 FROM settings_fact_state h
        WHERE h.scope_type = NEW.scope_type AND h.scope_id = NEW.scope_id AND h.setting_key = NEW.key
    ) THEN RAISE(ABORT, 'settings fact revision state is unavailable') END;
    INSERT INTO settings_fact_state (scope_type, scope_id, setting_key, revision)
    VALUES (NEW.scope_type, NEW.scope_id, NEW.key, 1)
    ON CONFLICT (scope_type, scope_id, setting_key) DO UPDATE SET revision = revision + 1;
END;

CREATE TRIGGER settings_fact_update BEFORE UPDATE ON settings
BEGIN
    UPDATE settings_fact_state SET revision = revision + 1
    WHERE scope_type = OLD.scope_type AND scope_id = OLD.scope_id AND setting_key = OLD.key;
    SELECT CASE WHEN changes() <> 1
        THEN RAISE(ABORT, 'settings fact revision state is unavailable') END;
    SELECT CASE WHEN (
        OLD.scope_type IS NOT NEW.scope_type OR OLD.scope_id IS NOT NEW.scope_id OR OLD.key IS NOT NEW.key
    ) AND EXISTS (
        SELECT 1 FROM settings s
        WHERE s.scope_type = NEW.scope_type AND s.scope_id = NEW.scope_id AND s.key = NEW.key
    ) AND NOT EXISTS (
        SELECT 1 FROM settings_fact_state h
        WHERE h.scope_type = NEW.scope_type AND h.scope_id = NEW.scope_id AND h.setting_key = NEW.key
    ) THEN RAISE(ABORT, 'settings fact revision state is unavailable') END;
    INSERT INTO settings_fact_state (scope_type, scope_id, setting_key, revision)
    SELECT NEW.scope_type, NEW.scope_id, NEW.key, 1
    WHERE OLD.scope_type IS NOT NEW.scope_type OR OLD.scope_id IS NOT NEW.scope_id OR OLD.key IS NOT NEW.key
    ON CONFLICT (scope_type, scope_id, setting_key) DO UPDATE SET revision = revision + 1;
END;

CREATE TRIGGER settings_fact_delete BEFORE DELETE ON settings
BEGIN
    UPDATE settings_fact_state SET revision = revision + 1
    WHERE scope_type = OLD.scope_type AND scope_id = OLD.scope_id AND setting_key = OLD.key;
    SELECT CASE WHEN changes() <> 1
        THEN RAISE(ABORT, 'settings fact revision state is unavailable') END;
END;
