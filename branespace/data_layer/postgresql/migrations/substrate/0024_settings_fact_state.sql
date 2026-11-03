-- Per-coordinate settings revisions; canonical events and typed decoding are unchanged.
CREATE TABLE settings_fact_state (
    scope_type TEXT COLLATE "C" NOT NULL,
    scope_id TEXT COLLATE "C" NOT NULL,
    setting_key TEXT COLLATE "C" NOT NULL,
    revision BIGINT NOT NULL CHECK(revision>=0),
    PRIMARY KEY(scope_type,scope_id,setting_key)
);
INSERT INTO settings_fact_state
SELECT scope_type,scope_id,key,0 FROM settings;

CREATE FUNCTION maintain_settings_fact_revision() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE affected bigint; prior_exists boolean;
BEGIN
    IF TG_OP<>'INSERT' THEN
        EXECUTE pg_catalog.format(
            'UPDATE %I.settings_fact_state SET revision=revision+1 '
            'WHERE scope_type=$1 AND scope_id=$2 AND setting_key=$3',TG_TABLE_SCHEMA)
        USING OLD.scope_type,OLD.scope_id,OLD.key;
        GET DIAGNOSTICS affected = ROW_COUNT;
        IF affected<>1 THEN RAISE EXCEPTION 'prior settings fact state is unavailable'; END IF;
    END IF;
    IF TG_OP='INSERT' OR (TG_OP='UPDATE' AND
        (OLD.scope_type,OLD.scope_id,OLD.key) IS DISTINCT FROM
        (NEW.scope_type,NEW.scope_id,NEW.key)) THEN
        EXECUTE pg_catalog.format(
            'UPDATE %I.settings_fact_state SET revision=revision+1 '
            'WHERE scope_type=$1 AND scope_id=$2 AND setting_key=$3',TG_TABLE_SCHEMA)
        USING NEW.scope_type,NEW.scope_id,NEW.key;
        GET DIAGNOSTICS affected = ROW_COUNT;
        IF affected=0 THEN
            -- An INSERT ... ON CONFLICT must not repair a missing head for
            -- an already represented physical source coordinate.
            EXECUTE pg_catalog.format(
                'SELECT EXISTS(SELECT 1 FROM %I.settings '
                'WHERE scope_type=$1 AND scope_id=$2 AND key=$3)',TG_TABLE_SCHEMA)
            INTO prior_exists USING NEW.scope_type,NEW.scope_id,NEW.key;
            IF prior_exists THEN RAISE EXCEPTION 'prior settings fact state is unavailable'; END IF;
            EXECUTE pg_catalog.format(
                'INSERT INTO %I.settings_fact_state AS retained VALUES($1,$2,$3,1) '
                'ON CONFLICT(scope_type,scope_id,setting_key) '
                'DO UPDATE SET revision=retained.revision+1',TG_TABLE_SCHEMA)
            USING NEW.scope_type,NEW.scope_id,NEW.key;
        END IF;
    END IF;
    IF TG_OP='DELETE' THEN RETURN OLD; END IF;
    RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION maintain_settings_fact_revision() FROM PUBLIC;
CREATE TRIGGER settings_fact_source BEFORE INSERT OR UPDATE OR DELETE ON settings
FOR EACH ROW EXECUTE FUNCTION maintain_settings_fact_revision();
